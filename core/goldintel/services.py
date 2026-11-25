"""Service facade used by the HTTP API and the AI advisor. Every function returns plain JSON-able
data with provenance (observed_at / source / confidence / assumptions)."""
from __future__ import annotations

import json
import re
import time
from statistics import median

from .crafting.leveling import SkillBands, plan as level_plan
from .crafting.ranking import rank
from .crafting.valuation import (Cheapest, CurrentMarketProvider, FirstAvailable, HistoricalProvider,
                                 UserCostProvider, VendorProvider)
from .db.repository import SQLiteRepository, now_ms
from .farming.engine import rankings as farm_rankings, session_gph
from .fees import FeeModel
from .flipping.engine import STRATEGIES, CapitalRules, allocate, check_alerts, evaluate_flip, signal_for
from .ledger import ledger
from .market.analysis import analyse_item, current_listings
from .market.history import DAY_MS, HistoryService, epoch_day
from .models import split_item_key

FEES = FeeModel()


class Services:
    def __init__(self, repo: SQLiteRepository, clock=now_ms) -> None:
        self.repo, self.h, self.clock = repo, HistoryService(repo), clock

    # ── helpers ─────────────────────────────────────────────────────────────
    def default_market(self) -> str | None:
        m = self.repo.get_setting("default_market")
        if m and self.repo.get_market(m):
            return m
        r = self.repo.one(
            """SELECT o.market_id, COUNT(*) n FROM auction_observation o JOIN market m USING (market_id)
               GROUP BY o.market_id ORDER BY m.provisional ASC, n DESC LIMIT 1""")
        return r["market_id"] if r else None

    def house_type(self, market_id: str) -> str:
        m = self.repo.get_market(market_id)
        return m.house_type if m else "unknown"

    def names(self, keys) -> dict[str, str | None]:
        ids = {split_item_key(k)[0] for k in keys}
        info = self.repo.items(ids)
        return {k: (info.get(split_item_key(k)[0]) or {}).get("name") for k in keys}

    def item_meta(self, item_id: int) -> dict:
        return self.repo.items([item_id]).get(item_id) or {}

    # ── maintenance ─────────────────────────────────────────────────────────
    def refresh_rollups(self, since_ms: int | None = None, *, batch_ids: list[int] | None = None,
                        include_provisional: bool = False) -> int:
        """Recompute daily aggregates. With batch_ids, only the (market, item, day) cells those batches
        touched (cheap; used after every import). Provisional Blizzard houses are skipped unless asked:
        nothing reads their rollups until they are matched to one of your markets."""
        prov = "" if include_provisional else \
            " AND market_id NOT IN (SELECT market_id FROM market WHERE provisional=1)"
        if batch_ids is not None:
            if not batch_ids:
                return 0
            rows = []
            for i in range(0, len(batch_ids), 500):
                chunk = batch_ids[i:i + 500]
                rows += self.repo.query(
                    f"SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                    f"WHERE batch_id IN ({','.join('?' * len(chunk))}){prov}", (DAY_MS, *chunk))
        else:
            since = since_ms if since_ms is not None else self.clock() - 2 * DAY_MS
            rows = self.repo.query("SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                                   f"WHERE observed_at >= ?{prov}", (DAY_MS, since))
        for r in rows:
            self.h.rollup_day(r["market_id"], r["item_key"], int(r["day"]))
        if rows:
            self.repo.set_setting("rollup_version", self.clock())   # cheap change marker for /api/version
        return len(rows)

    # ── status ──────────────────────────────────────────────────────────────
    def status(self) -> dict:
        q = self.repo.one
        last_batches = self.repo.query("SELECT market_id, source, scope, MAX(observed_at) at, COUNT(*) batches "
                                       "FROM ingest_batch GROUP BY market_id, source, scope ORDER BY at DESC")
        return {
            "now": self.clock(),
            "counts": {
                "observations": q("SELECT IFNULL(SUM(rows_accepted),0) n FROM ingest_batch")["n"],  # cheap; COUNT(*) scans millions
                "items": q("SELECT COUNT(*) n FROM item")["n"],
                "recipes": q("SELECT COUNT(*) n FROM recipe")["n"],
                "characters": q("SELECT COUNT(*) n FROM character")["n"],
                "transactions": q("SELECT COUNT(*) n FROM gold_transaction")["n"],
                "sessions": q("SELECT COUNT(*) n FROM farming_session")["n"],
            },
            "markets": [m for m in self.repo.query("SELECT * FROM market ORDER BY provisional, market_id")],
            "house_match": self.repo.get_setting("house_match"),
            "default_market": self.default_market(),
            "sources": last_batches,
            "diagnostics": self.repo.query("SELECT * FROM addon_diagnostic ORDER BY check_name"),
            "quality_issues": self.repo.query("SELECT kind, COUNT(*) n FROM data_quality_issue GROUP BY kind"),
            "attribution": {"everloot": self.repo.get_setting("attribution.everloot")},
            "last_addon_import": self.repo.get_setting("last_addon_import"),
            "ahfyi_backfill": self.repo.get_setting("ahfyi_backfill"),
            "sample_data": bool(self.repo.get_setting("sample_data", False)),
        }

    # ── items ───────────────────────────────────────────────────────────────
    def search_items(self, market_id: str, q: str = "", limit: int = 100) -> list[dict]:
        today = epoch_day(self.clock())
        rows = self.repo.query(
            """SELECT p.item_key, p.market_value, p.units_listed, p.day, p.confidence, i.name, i.quality
               FROM price_daily p LEFT JOIN item i ON i.item_id = CAST(p.item_key AS INTEGER)
               WHERE p.market_id=? AND p.day=(SELECT MAX(day) FROM price_daily x WHERE x.market_id=p.market_id
                                               AND x.item_key=p.item_key)
                 AND (?='' OR i.name LIKE ? OR p.item_key=?)
               ORDER BY p.units_listed DESC LIMIT ?""",
            (market_id, q, f"%{q}%", q, int(limit)))
        out = []
        for r in rows:
            a = analyse_item(self.repo, self.h, market_id, r["item_key"], self.clock(), r["name"])
            out.append({"item_key": r["item_key"], "name": r["name"], "quality": r["quality"],
                        "current": a.market_value, "live": a.live, "observed_at": a.observed_at,
                        "avg_30d": a.hist_avg_30d, "trend_7d": a.trends["7d"], "units": a.units,
                        "demand_per_day": a.demand.get("units_per_day"), "deviation": a.deviation_from_avg,
                        "confidence": a.confidence, "flags": [f.code for f in a.flags],
                        "profit_potential": _potential(a), "last_rollup_day": r["day"], "today": today})
        return out

    def item_detail(self, market_id: str, item_key: str, days: int = 60) -> dict:
        now = self.clock()
        iid, variant = split_item_key(item_key)
        meta = self.item_meta(iid)
        a = analyse_item(self.repo, self.h, market_id, item_key, now, meta.get("name"))
        hist = self.repo.price_daily(market_id, item_key, epoch_day(now) - days, epoch_day(now))
        listings = []
        if a.observed_at:
            listings = sorted(({"unit": l.unit, "quantity": l.quantity, "listings": l.listings}
                               for l in current_listings(self.repo, market_id, item_key, a.observed_at)),
                              key=lambda x: x["unit"])[:200]
        obs = self.repo.query(
            """SELECT observed_at, source, COUNT(*) rows, SUM(quantity) units, MIN(unit_buyout) min_unit
               FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=?
               GROUP BY observed_at, source ORDER BY observed_at DESC LIMIT 100""",
            (market_id, item_key, now - days * DAY_MS))
        held = sum(r["quantity"] for r in self.repo.query(
            "SELECT quantity FROM inventory_snapshot WHERE item_id=? AND observed_at=(SELECT MAX(observed_at) "
            "FROM inventory_snapshot s2 WHERE s2.character_id=inventory_snapshot.character_id "
            "AND s2.location=inventory_snapshot.location)", (iid,)))
        sig = signal_for(a, held_units=held)
        return {"analysis": a.to_dict(), "meta": meta, "variant": variant, "history": hist,
                "listings": listings, "snapshots": obs, "held_units": held, "signal": sig.__dict__}

    # ── flips / signals / capital ───────────────────────────────────────────
    def flips(self, market_id: str, strategy: str = "balanced", limit_items: int = 400) -> dict:
        import re
        from collections import Counter
        st = STRATEGIES[strategy]
        ht = self.house_type(market_id)
        today = epoch_day(self.clock())
        keys = [r["item_key"] for r in self.repo.query(
            """SELECT item_key, MAX(u) u FROM (
                 SELECT item_key, units_listed u FROM price_daily WHERE market_id=? AND day>=?
                 UNION ALL
                 SELECT item_key, quantity u FROM external_daily WHERE market_id=? AND day>=?)
               GROUP BY item_key ORDER BY u DESC LIMIT ?""",
            (market_id, today - 30, market_id, today - 30, limit_items))]
        names = self.names(keys)
        opps, signals, reasons = [], [], Counter()
        for k in keys:
            a = analyse_item(self.repo, self.h, market_id, k, self.clock(), names.get(k))
            o, why = evaluate_flip(self.repo, a, st, house_type=ht, fee_model=FEES)
            if o:
                opps.append(o.to_dict())
            else:
                for w in why[:1]:
                    reasons[re.sub(r"\s*\((have|cheapest)[^)]*\)", "", w)] += 1
            s = signal_for(a, flip=o)
            if s.signal != "WATCH" or a.live:
                signals.append({"item_key": k, "name": names.get(k), **s.__dict__, "market_value": a.market_value,
                                "median_30d": a.hist_median_30d, "observed_at": a.observed_at})
        opps.sort(key=lambda o: -o["expected_net_profit"])
        return {"strategy": st.__dict__, "opportunities": opps, "signals": signals, "evaluated": len(keys),
                "rejected": sum(reasons.values()),
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate, "house_type": ht}}

    # ── profession shuffles ─────────────────────────────────────────────────
    def shuffles(self, market_id: str, *, character_id: int | None = None, depth: int = 3,
                 min_roi: float = 0.05, disenchant: bool = True) -> dict:
        from .crafting.shuffle import DE_CLASSES, DE_QUALITIES, Price, ShuffleEngine
        now = self.clock()
        cut = FEES.cut_rate.get(self.house_type(market_id), 0.15)
        chars = {c["character_id"]: c["name"] for c in self.repo.characters()}
        scope = [character_id] if character_id else list(chars)
        owner: dict[int, str] = {}
        for cid in scope:
            for rid in self.repo.known_recipe_ids(cid):
                owner.setdefault(rid, chars.get(cid, str(cid)))
        recipes = [r for r in self.repo.recipes() if r.recipe_id in owner]
        enchanters = [chars.get(cid) for cid in scope
                      if any(p["name"] == "Enchanting" for p in self.repo.character_professions(cid))]
        cache: dict[int, Price | None] = {}

        def ah(item: int) -> Price | None:
            if item not in cache:
                a = analyse_item(self.repo, self.h, market_id, str(item), now)
                v = a.market_value if a.live and a.market_value else a.hist_median_30d
                cache[item] = Price(v, "AH now" if a.live and a.market_value else "AH 30-day median", a.observed_at,
                                    a.demand.get("units_per_day"), a.units) if v else None
            return cache[item]

        items_info: dict[int, dict] = {}

        def info(item: int) -> dict:
            if item not in items_info:
                items_info[item] = self.repo.items([item]).get(item) or {}
            return items_info[item]

        bands = self.repo.query("SELECT * FROM disenchant_band")
        mats: dict[str, list[tuple[int, float]]] = {}
        for m in self.repo.query("SELECT band_id, item_id, per_disenchant FROM disenchant_material"):
            mats.setdefault(m["band_id"], []).append((m["item_id"], m["per_disenchant"]))

        def de(item: int):
            i = info(item)
            if i.get("class_id") not in DE_CLASSES or i.get("quality") not in DE_QUALITIES or not i.get("item_level"):
                return None
            for b in bands:
                if (b["item_class"] == i["class_id"] and b["quality"] == i["quality"]
                        and (b["min_level"] or 0) <= i["item_level"] <= (b["max_level"] or 999)):
                    return mats.get(b["band_id"])
            return None

        vsell = {r["item_id"]: r["vendor_sell"] for r in self.repo.query(
            "SELECT item_id, vendor_sell FROM item WHERE vendor_sell > 0")}
        vbuy = {i: v[0] for i, v in self.repo.vendor_buy_prices().items()}
        eng = ShuffleEngine(recipes=recipes, ah_price=ah, vendor_buy=vbuy, vendor_sell=vsell, disenchant=de, cut=cut,
                            can_disenchant=disenchant and bool(enchanters), recipe_owner=owner)
        # start from anything a known recipe uses, plus disenchantable gear on the AH
        starts = set(eng.uses)
        if disenchant and enchanters:
            starts |= {int(r["item_key"]) for r in self.repo.query(
                """SELECT DISTINCT p.item_key FROM price_daily p JOIN item i ON i.item_id = CAST(p.item_key AS INTEGER)
                   WHERE p.market_id=? AND p.day>=? AND instr(p.item_key,'|')=0 AND i.class_id IN (2,4)
                     AND i.quality IN (2,3,4)""", (market_id, epoch_day(now) - 14))}
        found = eng.shuffles(sorted(starts), depth=max(1, min(depth, 4)), min_roi=min_roi)
        ids = {f["start_item"] for f in found}
        for f in found:
            for x in f["sells"]:
                ids.add(x["item"])
        def collect(d):
            ids.add(d["item"])
            for c in d.get("children", []) + d.get("other_reagents", []):
                collect(c)
        for f in found:
            collect(f["route"])
        names = {i: (self.repo.items([i]).get(i) or {}).get("name") for i in ids}
        return {"shuffles": found[:200], "names": {str(k): v for k, v in names.items()}, "cut_rate": cut,
                "recipes_known": len(recipes), "enchanters": enchanters, "starts_considered": len(starts),
                "disenchant_bands": len(bands), "depth": depth,
                "notes": ["prices are AH market values (or 30-day medians) and recorded vendor prices; they move",
                          "crafted outputs use the recipe's expected yield",
                          "disenchant results are Everloot's player-reported averages per item band",
                          "skill requirements for disenchanting aren't checked"]}

    # ── gold guides ─────────────────────────────────────────────────────────
    def guides(self, market_id: str | None, *, category: str | None = None, state: str | None = None,
               level: int | None = None, q: str = "", include_hidden: bool = False) -> dict:
        from .guides.service import load_library
        if not self.repo.one("SELECT 1 FROM guide WHERE origin='curated' LIMIT 1"):
            load_library(self.repo)
        cond, params = ["1=1"], []
        if category:
            cond.append("g.category=?"); params.append(category)
        if state:
            cond.append("g.user_state=?"); params.append(state)
        elif not include_hidden:
            cond.append("g.user_state!='hidden'")
        if level is not None:
            cond.append("(g.level_min IS NULL OR g.level_min<=?) AND (g.level_max IS NULL OR g.level_max>=?)")
            params += [level, level]
        if q:
            cond.append("(g.title LIKE ? OR g.summary LIKE ? OR s.name LIKE ?)"); params += [f"%{q}%"] * 3
        rows = self.repo.query(
            f"""SELECT g.*, s.name creator, s.platform FROM guide g LEFT JOIN guide_source s USING (source_key)
                WHERE {' AND '.join(cond)} ORDER BY g.published_at IS NULL, g.published_at DESC, g.added_at DESC LIMIT 300""", params)
        for r in rows:
            r["details"] = json.loads(r.pop("details_json") or "{}")
        sources = self.repo.query("SELECT * FROM guide_source ORDER BY follow DESC, name")
        cats = [r["category"] for r in self.repo.query("SELECT DISTINCT category FROM guide WHERE category IS NOT NULL")]
        return {"guides": rows, "sources": sources, "categories": sorted(cats),
                "feed": self.repo.get_setting("guides.feed"), "about": self.repo.get_setting("guides.library_about"),
                "market": market_id}

    def guide_check(self, market_id: str | None, guide_id: str) -> dict:
        """Check a guide against YOUR data: its items' prices now, its zones on the routes map, your own
        sessions there, and for vendor-flip guides the vendor items that currently beat the AH."""
        g = self.repo.one("SELECT * FROM guide WHERE guide_id=?", (guide_id,))
        if not g:
            raise ValueError("unknown guide")
        d = json.loads(g["details_json"] or "{}")
        ht = self.house_type(market_id) if market_id else "faction"
        cut = FEES.cut_rate.get(ht, 0.15)
        items = []
        for name in d.get("items") or []:
            r = self.repo.one("SELECT item_id, name, quality, vendor_sell FROM item WHERE lower(name)=lower(?)", (name,))
            if not r:
                items.append({"name": name, "found": False}); continue
            a = analyse_item(self.repo, self.h, market_id, str(r["item_id"]), self.clock(), r["name"]) if market_id else None
            items.append({"name": r["name"], "found": True, "item_id": r["item_id"], "quality": r["quality"],
                          "vendor_sell": r["vendor_sell"],
                          "market_value": a.market_value if a else None, "live": a.live if a else False,
                          "median_30d": a.hist_median_30d if a else None, "trend_7d": a.trends.get("7d") if a else None,
                          "observed_at": a.observed_at if a else None,
                          "demand_per_day": a.demand.get("units_per_day") if a else None,
                          "net_after_cut": int((a.market_value or a.hist_median_30d) * (1 - cut))
                          if a and (a.market_value or a.hist_median_30d) else None})
        zones = []
        for z in d.get("zones") or []:
            m = self.repo.one("SELECT map_id, name FROM map_name WHERE lower(name)=lower(?)", (z,))
            sess = self.repo.query("SELECT session_id FROM farming_session WHERE lower(zone)=lower(?) AND ended_at IS NOT NULL",
                                   (z,))
            zones.append({"name": z, "map_id": m["map_id"] if m else None, "your_sessions": len(sess)})
        observed = None
        zone_names = {z.lower() for z in d.get("zones") or []}
        if zone_names and market_id:
            mine = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "").lower() in zone_names]
            if mine:
                gph = sorted(x["gph_net_estimated"] for x in mine)
                observed = {"sessions": len(mine), "median_gph": round(gph[len(gph) // 2])}
        out = {"guide_id": guide_id, "items": items, "zones": zones, "your_result": observed,
               "claimed_gph": g["claimed_gph"], "claim_note": g["claim_note"], "user_gph": g["user_gph"],
               "cut_rate": cut, "market": market_id}
        if d.get("check") == "vendor_flips" and market_id:
            out["vendor_flips"] = self.vendor_flips(market_id)
        return out

    def vendor_flips(self, market_id: str, limit: int = 25) -> list[dict]:
        """Unlimited vendor items that sell on the AH for more than they cost, after the cut."""
        cut = FEES.cut_rate.get(self.house_type(market_id), 0.15)
        vend = self.repo.vendor_buy_prices()
        if not vend:
            return []
        have = {int(r["item_key"]) for r in self.repo.query(
            "SELECT DISTINCT item_key FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0", (market_id,))}
        names = self.repo.items([i for i in vend if i in have])
        out = []
        for iid, (price, source, _) in vend.items():
            if iid not in have:
                continue
            a = analyse_item(self.repo, self.h, market_id, str(iid), self.clock(), (names.get(iid) or {}).get("name"))
            sell = a.market_value if a.live and a.market_value else a.hist_median_30d
            if not sell:
                continue
            net = int(sell * (1 - cut))
            if net <= price:
                continue
            out.append({"item_id": iid, "name": a.name, "vendor_price": price, "vendor_source": source,
                        "ah_value": sell, "basis": "now" if a.live and a.market_value else "30-day median",
                        "profit_per_unit": net - price, "roi": round((net - price) / price, 3) if price else None,
                        "demand_per_day": a.demand.get("units_per_day"), "units_listed": a.units,
                        "observed_at": a.observed_at})
        return sorted(out, key=lambda x: -x["profit_per_unit"])[:limit]

    def set_guide_state(self, guide_id: str, *, state: str | None = None, notes: str | None = None,
                        user_gph: int | None = None, status: str | None = None) -> dict:
        if not self.repo.one("SELECT 1 FROM guide WHERE guide_id=?", (guide_id,)):
            raise ValueError("unknown guide")
        if state is not None:
            if state not in ("new", "saved", "tried", "hidden"):
                raise ValueError("state must be new|saved|tried|hidden")
            self.repo.conn.execute("UPDATE guide SET user_state=? WHERE guide_id=?", (state, guide_id))
        if notes is not None:
            self.repo.conn.execute("UPDATE guide SET user_notes=? WHERE guide_id=?", (notes[:4000], guide_id))
        if user_gph is not None:
            self.repo.conn.execute("UPDATE guide SET user_gph=? WHERE guide_id=?", (max(0, int(user_gph)), guide_id))
        if status is not None:
            if status not in ("active", "caution", "exploit_banned", "nerfed", "unreviewed"):
                raise ValueError("bad status")
            self.repo.conn.execute("UPDATE guide SET status=? WHERE guide_id=?", (status, guide_id))
        self.repo.commit()
        return self.repo.one("SELECT guide_id, user_state, user_notes, user_gph, status FROM guide WHERE guide_id=?",
                             (guide_id,))

    def add_guide_link(self, url: str, title: str | None, category: str | None) -> dict:
        from .guides.service import guess_category, video_id
        url = url.strip()
        if not re.match(r"^https://", url):
            raise ValueError("link must start with https://")
        vid = video_id(url)
        gid = f"yt:{vid}" if vid else "web:" + re.sub(r"[^a-z0-9]+", "-", url.lower())[8:90]
        title = (title or "").strip() or url
        self.repo.conn.execute(
            """INSERT OR IGNORE INTO guide (guide_id, kind, title, url, category, status, details_json, origin, added_at,
                                            user_state) VALUES (?,?,?,?,?,'unreviewed','{}','user',?,'saved')""",
            (gid, "video" if vid else "article", title[:300], url, category or guess_category(title), self.clock()))
        self.repo.commit()
        return self.repo.one("SELECT * FROM guide WHERE guide_id=?", (gid,))

    # ── farming routes ──────────────────────────────────────────────────────
    def _valuer(self, market_id):
        from .farming.route_value import ItemValuer
        return ItemValuer(self.repo, self.h, market_id, self.clock(), FEES,
                          self.house_type(market_id) if market_id else "faction")

    def world(self, map_id: int | None, market_id: str | None, *, level_min: int | None = None,
              level_max: int | None = None, include_unknown_level: bool = True, drops_only: bool = False) -> dict:
        """Maps with positions and the mobs/nodes on them, optionally only mobs in a level range
        (nodes have no level and always pass) and only sources with usable drop data."""
        from .farming.route_value import MIN_SAMPLE, drop_tables, visit_value
        cte = f"""WITH t AS (SELECT map_id, kind, ref_id, MAX(name) name, COUNT(*) points,
                                 GROUP_CONCAT(DISTINCT source) sources, MIN(level) lo, MAX(level) hi
                          FROM world_position {"WHERE map_id=?" if map_id is not None else ""}
                          GROUP BY map_id, kind, ref_id),
                     d AS (SELECT DISTINCT CASE WHEN npc_id IS NOT NULL THEN 'npc' ELSE 'object' END kind,
                                  COALESCE(npc_id, object_id) ref_id
                           FROM loot_table_entry WHERE drop_rate IS NOT NULL AND sample_size >= {MIN_SAMPLE})"""
        cond, params = ["1=1"], ([map_id] if map_id is not None else [])
        if level_min is not None or level_max is not None:
            lo, hi = level_min if level_min is not None else 0, level_max if level_max is not None else 999
            cond.append("(t.kind != 'npc' OR (t.lo IS NULL AND ?) OR (t.hi >= ? AND t.lo <= ?))")
            params += [1 if include_unknown_level else 0, lo, hi]
        if drops_only:
            cond.append("d.ref_id IS NOT NULL")
        where = " AND ".join(cond)
        maps = self.repo.query(
            f"""{cte.replace("WHERE map_id=?", "")}
                SELECT t.map_id, n.name, SUM(t.points) points, COUNT(*) things,
                       SUM(d.ref_id IS NOT NULL) with_drops, b.left_ IS NOT NULL has_bounds
                FROM t LEFT JOIN d ON d.kind=t.kind AND d.ref_id=t.ref_id
                       LEFT JOIN map_name n ON n.map_id=t.map_id LEFT JOIN map_bounds b ON b.map_id=t.map_id
                WHERE {where} GROUP BY t.map_id ORDER BY n.name IS NULL, n.name, points DESC""",
            params[1:] if map_id is not None else params)
        things = []
        if map_id is not None:
            things = self.repo.query(
                f"""{cte} SELECT t.kind, t.ref_id, t.name, t.points, t.sources, t.lo min_level, t.hi max_level,
                                 d.ref_id IS NOT NULL has_drops
                       FROM t LEFT JOIN d ON d.kind=t.kind AND d.ref_id=t.ref_id
                       WHERE {where} ORDER BY t.points DESC LIMIT 500""", params)
            tables = drop_tables(self.repo, [(t["kind"], t["ref_id"]) for t in things])
            valuer = self._valuer(market_id)
            for t in things:
                v = visit_value(tables.get((t["kind"], t["ref_id"]), []), valuer)
                t["value_per_visit"] = v["value"] if any(m["used"] for m in v["materials"]) else None
                t["materials"] = v["materials"][:6]
        return {"maps": maps, "things": things, "market": market_id}

    def farm_route(self, market_id: str | None, map_id: int, refs: list[tuple[str, int]], *, w=None, h=None,
                   speed=None, gather_s=None, kill_s=None) -> dict:
        from .farming.engine import plan_route
        from .farming.route_value import drop_tables, evaluate
        where = " OR ".join("(kind=? AND ref_id=?)" for _ in refs)
        rows = self.repo.query(f"SELECT kind, ref_id, name, x, y, source FROM world_position WHERE map_id=? AND ({where})",
                               (map_id, *[v for r in refs for v in r]))
        if not rows:
            return {"points": [], "route": None, "note": "no positions for these on this map"}
        # merge sightings that are practically the same spot (within ~1% of the map)
        cells: dict[tuple, dict] = {}
        for p in rows:
            c = cells.setdefault((p["kind"], p["ref_id"], round(p["x"]), round(p["y"])),
                                 {**p, "sightings": 0, "_x": 0.0, "_y": 0.0})
            c["sightings"] += 1
            c["_x"] += p["x"]
            c["_y"] += p["y"]
        pts = []
        for c in cells.values():
            c["x"], c["y"] = round(c.pop("_x") / c["sightings"], 2), round(c.pop("_y") / c["sightings"], 2)
            pts.append(c)
        pts.sort(key=lambda p: -p["sightings"])
        dropped = max(0, len(pts) - 250)
        pts = pts[:250]
        size_source = "you" if w and h else None
        if not (w and h):
            bnd = self.repo.one("SELECT left_, top_, right_, bottom_ FROM map_bounds WHERE map_id=?", (map_id,))
            if bnd:
                w, h = abs(bnd["right_"] - bnd["left_"]), abs(bnd["bottom_"] - bnd["top_"])
                size_source = "Everloot map bounds (player-reported)"
        route = plan_route([(p["x"], p["y"]) for p in pts], map_width_yards=w, map_height_yards=h,
                           speed_yards_per_s=speed)
        if size_source:
            route.setdefault("assumptions", []).append(f"map size {round(w)} x {round(h)} yd from {size_source}")
        if dropped:
            route.setdefault("assumptions", []).append(f"{dropped} rarely-seen spots left out (250 busiest kept)")
        names = {(p["kind"], p["ref_id"]): p["name"] for p in rows if p["name"]}
        ev = evaluate(pts, route, drop_tables(self.repo, refs), self._valuer(market_id), gather_s=gather_s,
                      kill_s=kill_s, speed=speed, names=names)
        mn = self.repo.one("SELECT name FROM map_name WHERE map_id=?", (map_id,))
        observed = None
        if mn:
            sessions = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "") == mn["name"]] \
                if market_id else []
            if sessions:
                gph = sorted(x["gph_net_estimated"] for x in sessions)
                observed = {"zone": mn["name"], "sessions": len(sessions), "median_gph": round(gph[len(gph) // 2])}
        ev["your_sessions_here"] = observed
        return {"points": pts, "route": route, "raw_sightings": len(rows), "evaluation": ev, "market": market_id}

    # ── neutral <-> faction auction house flips ──────────────────────────────
    def house_pairs(self, market_id: str) -> list[tuple[str, str]]:
        """(faction market, neutral market) pairs on the same region and ruleset."""
        m = self.repo.get_market(market_id)
        if not m or m.provisional or not m.ruleset:
            return []
        base = f"forever.{m.region}.{m.ruleset}"
        if m.faction == "neutral":
            return [(f"{base}.{f}", market_id) for f in ("alliance", "horde") if self.repo.get_market(f"{base}.{f}")]
        return [(market_id, f"{base}.neutral")]

    def last_scan(self, market_id: str) -> dict | None:
        r = self.repo.one("""SELECT observed_at, source, complete FROM ingest_batch WHERE market_id=? AND status!='failed'
                             AND scope='all' ORDER BY observed_at DESC LIMIT 1""", (market_id,))
        return dict(r) if r else None

    def cross_ah(self, market_id: str, min_roi: float | None = None, limit_items: int = 600) -> dict:
        import re
        from collections import Counter
        from .flipping.crossah import MIN_ROI, evaluate_cross
        roi = MIN_ROI if min_roi is None else min_roi
        today, now = epoch_day(self.clock()), self.clock()
        pairs_out, opps, reasons, evaluated = [], [], Counter(), 0
        for fac, neu in self.house_pairs(market_id):
            fm = self.repo.get_market(fac)
            info = {"faction_market": fac, "neutral_market": neu, "faction": fm.faction if fm else None,
                    "faction_last_scan": self.last_scan(fac), "neutral_last_scan": self.last_scan(neu)}
            pairs_out.append(info)
            if not self.repo.get_market(neu) or not info["neutral_last_scan"]:
                continue
            q = """SELECT item_key FROM price_daily WHERE market_id=? AND day>=?
                   UNION SELECT item_key FROM external_daily WHERE market_id=? AND day>=?"""
            fk = {r["item_key"] for r in self.repo.query(q, (fac, today - 30, fac, today - 30))}
            nk = {r["item_key"] for r in self.repo.query(q, (neu, today - 30, neu, today - 30))}
            keys = sorted(fk & nk)[:limit_items]
            names = self.names(keys)
            for k in keys:
                evaluated += 1
                af = analyse_item(self.repo, self.h, fac, k, now, names.get(k))
                an = analyse_item(self.repo, self.h, neu, k, now, names.get(k))
                for buy, sell, bf, sf in ((an, af, "neutral", info["faction"]), (af, an, info["faction"], "neutral")):
                    o, why = evaluate_cross(self.repo, buy, sell, buy_faction=bf, sell_faction=sf,
                                            sell_house_type=self.house_type(sell.market_id), fee_model=FEES,
                                            now=now, min_roi=roi)
                    if o:
                        opps.append(o.to_dict())
                    else:
                        for w in why[:1]:
                            reasons[re.sub(r"\s*\((cheapest)[^)]*\)", "", w)] += 1
        opps.sort(key=lambda o: -o["profit"])
        return {"pairs": pairs_out, "opportunities": opps, "evaluated": evaluated, "min_roi": roi,
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate}}

    def capital_plan(self, market_id: str, strategy: str, rules: CapitalRules) -> dict:
        from .flipping.engine import FlipOpportunity
        f = self.flips(market_id, strategy)
        opps = [FlipOpportunity(**o) for o in f["opportunities"]]
        allocs, summ = allocate(opps, rules)
        return {"allocations": [a.__dict__ for a in allocs], "summary": summ, "strategy": strategy}

    # ── crafting ────────────────────────────────────────────────────────────
    def _providers(self, market_id: str, method: str, user_costs: dict[int, int] | None = None):
        now = self.clock()
        vendor = VendorProvider(self.repo.vendor_buy_prices())
        cur = CurrentMarketProvider(self.h, market_id, now)
        if method == "historical":
            reag = Cheapest([vendor, HistoricalProvider(self.h, market_id, now)])
        elif method == "user":
            reag = FirstAvailable([UserCostProvider(user_costs or {}), Cheapest([vendor, cur])])
        else:
            reag = Cheapest([vendor, cur])
        return reag, cur

    def crafting(self, market_id: str, *, character_id: int | None = None, method: str = "current",
                 capital: int | None = None, user_costs: dict[int, int] | None = None) -> dict:
        recipes = self.repo.recipes()
        if character_id:
            known = self.repo.known_recipe_ids(character_id)
            recipes = [r for r in recipes if r.recipe_id in known]
        reag, out = self._providers(market_id, method, user_costs)
        res = rank(self.repo, self.h, recipes, market_id=market_id, now=self.clock(), reagent_prices=reag,
                   output_prices=out, fee_model=FEES, house_type=self.house_type(market_id), capital=capital)
        names = self.names({str(x["item_id"]) for r in res["all"] for x in r["reagents"] + r["outputs"]})
        res["item_names"] = names
        res["method"] = method
        res["recipes_considered"] = len(recipes)
        return res

    def leveling(self, market_id: str, character_id: int, profession: str, target: int) -> dict:
        pid = self.repo.profession_id(profession)
        if pid is None:
            raise ValueError("unknown profession")
        prof = {p["profession_id"]: p for p in self.repo.character_professions(character_id)}.get(pid)
        if not prof:
            raise ValueError("character does not have this profession recorded")
        recipes = self.repo.recipes(pid)
        rows = self.repo.recipe_rows()
        bands = {r.recipe_id: SkillBands(rows[r.recipe_id]["skill_orange"], rows[r.recipe_id]["skill_yellow"],
                                         rows[r.recipe_id]["skill_green"], rows[r.recipe_id]["skill_grey"])
                 for r in recipes if all(rows[r.recipe_id].get(k) is not None
                                         for k in ("skill_orange", "skill_yellow", "skill_green", "skill_grey"))}
        reag, _ = self._providers(market_id, "current")
        cost = {}
        for r in recipes:
            total = 0
            for rg in r.reagents:
                pp = reag.price(rg.item_id)
                if pp is None:
                    total = None
                    break
                total += pp.value * rg.quantity
            cost[r.recipe_id] = total
        p = level_plan(recipes, bands, cost, current=prof["skill"], target=target,
                       known=self.repo.known_recipe_ids(character_id))
        names = self.names({str(i) for i in p.shopping_list})
        return {"plan": {**p.__dict__, "steps": [s.__dict__ for s in p.steps]}, "item_names": names,
                "profession": profession, "current": prof["skill"],
                "note": "Skill thresholds (yellow/green/grey) come from your own data: enter verified values in "
                        "the thresholds form on this page. The planner never guesses them."}

    # ── farming ─────────────────────────────────────────────────────────────
    def farming(self, market_id: str) -> dict:
        cur = CurrentMarketProvider(self.h, market_id, self.clock())
        sessions = []
        for s in self.repo.query("SELECT session_id FROM farming_session WHERE ended_at IS NOT NULL ORDER BY started_at DESC LIMIT 200"):
            try:
                sessions.append(session_gph(self.repo, s["session_id"], cur, fee_model=FEES,
                                            house_type=self.house_type(market_id)).__dict__)
            except ValueError:
                pass
        return {"rankings": farm_rankings(self.repo, cur, fee_model=FEES, house_type=self.house_type(market_id)),
                "sessions": sessions}

    # ── ledger / characters / portfolio ─────────────────────────────────────
    def ledger(self, days: int = 30, character_id: int | None = None) -> dict:
        now = self.clock()
        out = {}
        for label, d in (("day", 1), ("week", 7), ("month", 30), ("range", days)):
            out[label] = ledger.summary(self.repo, since=now - d * DAY_MS, until=now + 1, character_id=character_id)
        out["lifetime"] = ledger.summary(self.repo, since=0, until=now + 1, character_id=character_id)
        out["balances"] = ledger.balances(self.repo)
        out["balance_history"] = ledger.balance_history(self.repo, character_id)
        out["recent"] = self.repo.query(
            "SELECT t.*, c.name AS character FROM gold_transaction t LEFT JOIN character c USING (character_id) "
            "ORDER BY occurred_at DESC LIMIT 200")
        hours = self.repo.one("SELECT SUM(ended_at-started_at) ms FROM farming_session WHERE ended_at IS NOT NULL")["ms"]
        farm_income = out["lifetime"]["by_group"].get("Farming (in)", 0)
        out["farming_gph_observed_raw"] = round(farm_income / (hours / 3_600_000)) if hours else None
        return out

    def characters(self) -> list[dict]:
        out = []
        bal = {b["character_id"]: b for b in ledger.balances(self.repo)}
        for c in self.repo.characters():
            cid = c["character_id"]
            out.append({**c, "gold": bal.get(cid, {}).get("copper"), "gold_observed_at": bal.get(cid, {}).get("observed_at"),
                        "professions": self.repo.character_professions(cid),
                        "known_recipes": len(self.repo.known_recipe_ids(cid)),
                        "inventory": self.repo.latest_inventory(cid),
                        "sessions": self.repo.one("SELECT COUNT(*) n FROM farming_session WHERE character_id=?", (cid,))["n"],
                        "income_30d": ledger.summary(self.repo, since=self.clock() - 30 * DAY_MS, until=self.clock() + 1,
                                                     character_id=cid)["net"]})
        return out

    def portfolio(self) -> dict:
        rows = self.repo.query("SELECT * FROM portfolio_position ORDER BY acquired_at DESC")
        now = self.clock()
        out, invested, value = [], 0, 0
        for r in rows:
            pv = self.h.live_price(r["market_id"], r["item_key"], now)
            cost = r["quantity"] * r["unit_cost"]
            cur = pv.value * r["quantity"] if (r["status"] == "open" and pv.is_live) else None
            realized = (r["unit_sale"] * r["quantity"] - cost) if r["status"] == "sold" and r["unit_sale"] else None
            if r["status"] == "open":
                invested += cost
                value += cur or 0
            out.append({**r, "cost": cost, "current_value": cur, "unrealized": (cur - cost) if cur is not None else None,
                        "realized": realized, "price_live": pv.is_live, "price_observed_at": pv.observed_at})
        names = self.names({r["item_key"] for r in rows})
        for r in out:
            r["name"] = names.get(r["item_key"])
        return {"positions": out, "open_cost": invested, "open_value_live": value,
                "note": "Open value uses live prices only; stale positions show no value (not zero)."}

    # ── overview ────────────────────────────────────────────────────────────
    def overview(self, market_id: str | None) -> dict:
        led = self.ledger(30)
        res: dict = {"market_id": market_id, "total_gold": sum((b["copper"] or 0) for b in led["balances"]),
                     "gold_observed_at": max((b["observed_at"] or 0 for b in led["balances"]), default=None),
                     "daily_net": led["day"]["net"], "weekly_net": led["week"]["net"], "monthly_net": led["month"]["net"],
                     "best_farm": None, "best_craft": None, "best_flip": None, "alerts": [], "movers": [],
                     "profession_performance": []}
        if not market_id:
            return res
        res["alerts"] = check_alerts(self.repo, self.h, self.clock())
        an = self.names({a["item_key"] for a in res["alerts"]})
        for a in res["alerts"]:
            a["name"] = an.get(a["item_key"])
        fr = self.farming(market_id)["rankings"]["highest_gph"]
        res["best_farm"] = fr[0] if fr else None
        try:
            cr = self.crafting(market_id)
            res["best_craft"] = cr["best_immediate"][0] if cr["best_immediate"] else None
            perf: dict[str, list] = {}
            for r in cr["all"]:
                if r["profit"] is not None:
                    perf.setdefault(r["profession"], []).append(r["profit"])
            res["profession_performance"] = [{"profession": p, "recipes": len(v), "median_profit": round(median(v)),
                                              "profitable": sum(1 for x in v if x > 0)} for p, v in perf.items()]
        except Exception as e:  # noqa: BLE001 - overview must render even if one panel fails
            res["errors"] = [f"crafting: {e}"]
        fl = self.flips(market_id, "balanced")
        res["best_flip"] = fl["opportunities"][0] if fl["opportunities"] else None
        movers = [s for s in self.search_items(market_id, limit=200) if s["live"] and s["trend_7d"] is not None]
        movers.sort(key=lambda s: -abs(s["trend_7d"]))
        res["movers"] = movers[:10]
        return res


def _potential(a) -> str | None:
    if not a.live or not a.hist_median_30d or not a.market_value:
        return None
    r = a.market_value / a.hist_median_30d
    return "buy-side" if r < 0.85 else "sell-side" if r > 1.15 else "neutral"

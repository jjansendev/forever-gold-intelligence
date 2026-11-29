"""Services: world maps, farming routes and farming (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations


from ..crafting.valuation import (CurrentMarketProvider)
from ..farming.engine import rankings as farm_rankings, session_gph
from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..trust_rows import farm_trust

from ._common import ServicesPart, shared


class FarmingMixin(ServicesPart):
    # ── farming routes ──────────────────────────────────────────────────────
    def _valuer(self, market_id):
        from ..farming.route_value import ItemValuer
        return ItemValuer(self.repo, self.h, market_id, self.clock(), FEES,
                          self.house_type(market_id) if market_id else "faction")

    def world(self, map_id: int | None, market_id: str | None, *, level_min: int | None = None,
              level_max: int | None = None, include_unknown_level: bool = True, drops_only: bool = False) -> dict:
        """Maps with positions and the mobs/nodes on them, optionally only mobs in a level range
        (nodes have no level and always pass) and only sources with usable drop data."""
        from ..farming.route_value import MIN_COIN_KILLS, MIN_SAMPLE, coin_table, drop_tables, visit_value
        # Levels: what you saw in game (npc_level, from target/mouseover) beats levels reported with
        # sightings, which can be wrong or from before Forever changed a zone. Your own loot records
        # (source addon) come next.
        cte = f"""WITH w AS (SELECT map_id, kind, ref_id, MAX(name) name, COUNT(*) points,
                                 GROUP_CONCAT(DISTINCT source) sources,
                                 COALESCE(MIN(CASE WHEN source='addon' THEN level END), MIN(level)) lo,
                                 COALESCE(MAX(CASE WHEN source='addon' THEN level END), MAX(level)) hi,
                                 MAX(CASE WHEN source='addon' AND level IS NOT NULL THEN 1 ELSE 0 END) own_level
                          FROM world_position {"WHERE map_id=?" if map_id is not None else ""}
                          GROUP BY map_id, kind, ref_id),
                     t AS (SELECT w.map_id, w.kind, w.ref_id, w.name, w.points, w.sources,
                                  COALESCE(l.level_min, w.lo) lo, COALESCE(l.level_max, w.hi) hi,
                                  CASE WHEN l.npc_id IS NOT NULL OR w.own_level=1 THEN 'you' WHEN w.lo IS NOT NULL
                                       THEN 'reported' END level_source
                           FROM w LEFT JOIN npc_level l ON w.kind='npc' AND l.npc_id=w.ref_id),
                     d AS (SELECT DISTINCT CASE WHEN npc_id IS NOT NULL THEN 'npc' ELSE 'object' END kind,
                                  COALESCE(npc_id, object_id) ref_id
                           FROM loot_table_entry WHERE drop_rate IS NOT NULL AND sample_size >= {MIN_SAMPLE}
                           UNION SELECT 'npc', npc_id FROM npc_coin GROUP BY npc_id
                                 HAVING SUM(kills) >= {MIN_COIN_KILLS})"""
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
                f"""{cte} SELECT t.kind, t.ref_id, t.name, t.points, t.sources, t.lo min_level, t.hi max_level, t.level_source,
                                 d.ref_id IS NOT NULL has_drops
                       FROM t LEFT JOIN d ON d.kind=t.kind AND d.ref_id=t.ref_id
                       WHERE {where} ORDER BY t.points DESC LIMIT 500""", params)
            refs = [(t["kind"], t["ref_id"]) for t in things]
            tables, coins = drop_tables(self.repo, refs), coin_table(self.repo, refs)
            valuer = self._valuer(market_id)
            for t in things:
                key = (t["kind"], t["ref_id"])
                v = visit_value(tables.get(key, []), valuer, coins.get(key))
                t["value_per_visit"] = v["value"] if v["counted"] else None
                t["materials"] = v["materials"][:6]
                t["coin"] = v["coin"]
        return {"maps": maps, "things": things, "market": market_id}

    def farm_route(self, market_id: str | None, map_id: int, refs: list[tuple[str, int]], *, w=None, h=None,
                   speed=None, gather_s=None, kill_s=None) -> dict:
        from ..farming.engine import plan_route, route_stops
        from ..farming.route_value import coin_table, drop_tables, evaluate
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
                      kill_s=kill_s, speed=speed, names=names, coins=coin_table(self.repo, refs))
        mn = self.repo.one("SELECT name FROM map_name WHERE map_id=?", (map_id,))
        observed = None
        if mn:
            sessions = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "") == mn["name"]] \
                if market_id else []
            if sessions:
                gph = sorted(x["gph_net_estimated"] for x in sessions)
                observed = {"zone": mn["name"], "sessions": len(sessions), "median_gph": round(gph[len(gph) // 2])}
        ev["your_sessions_here"] = observed
        stops = route_stops(pts, route["order"], map_width_yards=w, map_height_yards=h)
        return {"points": pts, "route": route, "stops": stops, "raw_sightings": len(rows), "evaluation": ev,
                "market": market_id, "map_id": map_id, "zone": mn["name"] if mn else None,
                "map_yards": [round(w), round(h)] if w and h else None}

    def active_route(self) -> dict | None:
        return self.repo.get_setting("route.active")

    def set_active_route(self, spec: dict | None) -> dict | None:
        """The route shown on the in-game world map (via GoldIntelData.lua). spec: map_id, refs, name."""
        if not spec:
            self.repo.set_setting("route.active", None)
            self.repo.commit()
            return None
        refs = [(str(k), int(v)) for k, v in spec["refs"]][:60]
        mid = int(spec["map_id"])
        d = self.farm_route(None, mid, refs, w=spec.get("w"), h=spec.get("h"), speed=spec.get("speed"))
        if not d.get("route"):
            raise ValueError(d.get("note") or "no positions for that route")
        val = {"map_id": mid, "refs": [list(r) for r in refs], "name": str(spec.get("name") or d.get("zone") or f"map {mid}")[:80],
               "w": spec.get("w"), "h": spec.get("h"), "speed": spec.get("speed"), "set_at": self.clock(),
               "stops": len(d["stops"])}
        self.repo.set_setting("route.active", val)
        self.repo.commit()
        return val

    # ── farming ─────────────────────────────────────────────────────────────
    @shared
    def farming(self, market_id: str) -> dict:
        cur = CurrentMarketProvider(self.h, market_id, self.clock(), selling=True)
        sessions = []
        for s in self.repo.query("SELECT session_id FROM farming_session WHERE ended_at IS NOT NULL ORDER BY started_at DESC LIMIT 200"):
            try:
                sessions.append(session_gph(self.repo, s["session_id"], cur, fee_model=FEES,
                                            house_type=self.house_type(market_id)).__dict__)
            except ValueError:
                pass
        # what actually came in (coin + matched AH sales − consumables), next to the estimate (GI-096)
        from ..farming.realized import BASIS as REALIZED_BASIS, by_zone, realized_by_session
        real = realized_by_session(self.repo)
        for x in sessions:
            r = real.get(x["session_id"])
            x["realized"] = r
            x["realized_sales"] = r["ah_sales"] if r and r["units_sold"] else None
        rankings = farm_rankings(self.repo, cur, fee_model=FEES, house_type=self.house_type(market_id))
        zones = by_zone(self.repo.query("SELECT session_id, zone FROM farming_session WHERE ended_at IS NOT NULL"), real)
        for lst in rankings.values():
            if isinstance(lst, list):
                for z in lst:
                    z.update(zones.get(z.get("zone"), {"realized_gph": None, "sold_share": None}))
                    z.update(farm_trust(z.get("sessions"), z.get("data_as_of"), self.clock()))
        for x in sessions:
            x.update(farm_trust(1, x.get("data_as_of"), self.clock()))
        return {"rankings": rankings, "sessions": sessions, "realized_basis": REALIZED_BASIS}

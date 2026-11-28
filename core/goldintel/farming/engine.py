"""Farming engine: gold per hour from recorded sessions (observed) and from verified drop data
(theoretical, only with user-supplied kill/gather rate), rankings, and a route planner.

Never invented: coordinates come from world_position (Everloot/addon), drop rates from
loot_table_entry with their tier and sample size, GPH from sessions. Theoretical figures are
always labelled 'estimate' with their inputs.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from statistics import median

from ..db.repository import SQLiteRepository
from ..fees import FeeModel, ah_cut
from ..crafting.valuation import PriceProvider

HOUR_MS = 3_600_000
# Mainline-style trade goods subclasses (classID 7); applied only when the client reported them.
TRADE_GOODS = {5: "cloth", 6: "leather", 7: "metal_stone", 8: "cooking", 9: "herb", 10: "elemental"}


@dataclass
class SessionGPH:
    session_id: int
    character_id: int | None
    zone: str | None
    hours: float
    raw_gold: int                    # looted coin (observed)
    item_value: int                  # items x market value (theoretical market value)
    item_value_priced_share: float   # share of item units that had a price
    vendor_floor: int                # items x vendor sell price
    est_ah_fees: int
    consumables: int
    net_estimated: int               # raw + item value - fees - consumables (assumes all sells)
    gph_raw: float
    gph_gross: float
    gph_net_estimated: float
    realized_sales: int | None       # unknown until sales are matched in the ledger
    category: str
    unpriced_items: list[int]
    data_as_of: int | None
    assumptions: list[str] = field(default_factory=list)


def _category(repo: SQLiteRepository, items: dict[int, int]) -> str:
    info = repo.items(items)
    tally: dict[str, int] = {}
    for iid, q in items.items():
        r = info.get(iid) or {}
        cat = TRADE_GOODS.get(r.get("subclass_id")) if r.get("class_id") == 7 else None
        tally[cat or "other"] = tally.get(cat or "other", 0) + q
    if not tally:
        return "raw_gold"
    return max(tally, key=tally.get)


def session_gph(repo: SQLiteRepository, session_id: int, prices: PriceProvider, *, fee_model: FeeModel,
                house_type: str = "faction", sell_through: float | None = None) -> SessionGPH:
    s = repo.one("SELECT * FROM farming_session WHERE session_id=?", (session_id,))
    if not s or not s["ended_at"]:
        raise ValueError("session not found or still running")
    hours = (s["ended_at"] - s["started_at"]) / HOUR_MS
    if hours <= 0:
        raise ValueError("session has no duration")
    notes = json.loads(s["notes"] or "{}")
    raw = int(notes.get("lootCopper", 0))
    items = {r["item_id"]: r["quantity"] for r in repo.query(
        "SELECT item_id, quantity FROM farming_session_item WHERE session_id=?", (session_id,))}
    info = repo.items(items)
    value = vendor = fees = 0
    vendored = 0                          # value sold to a vendor: certain, so sell-through doesn't apply
    no_sell: list[int] = []
    priced_units = 0
    unpriced: list[int] = []
    stamps: list[int] = []
    for iid, q in items.items():
        vend = (info.get(iid) or {}).get("vendor_sell") or 0
        if (info.get(iid) or {}).get("vendor_sell") is None:
            no_sell.append(iid)
        vendor += vend * q
        pp = prices.price(iid)
        if pp is None:
            unpriced.append(iid)
            vendored += vend * q          # fall back to vendor value, counted as such
            continue
        priced_units += q
        if pp.observed_at:
            stamps.append(pp.observed_at)
        ah_net = pp.value * q - ah_cut(pp.value * q, house_type, fee_model)[0]
        if vend * q >= ah_net:
            vendored += vend * q          # better to vendor
        else:
            value += pp.value * q
            fees += ah_cut(pp.value * q, house_type, fee_model)[0]
    st = 1.0 if sell_through is None else sell_through
    total_units = sum(items.values()) or 1
    net = raw + vendored + round((value - fees) * st) - s["consumables_cost"]
    value += vendored
    assumptions = ["item value = current market value; realized sales may differ",
                   f"sell-through assumed {st:.0%}" + (" (not measured)" if sell_through is None else "")]
    if unpriced:
        assumptions.append(f"{len(unpriced)} item type(s) without a market price valued at vendor price")
    if no_sell:
        assumptions.append(f"{len(no_sell)} item type(s) with no known vendor price yet (counted as 0 if not on the AH)")
    if s["consumables_cost"] == 0:
        assumptions.append("consumable costs not recorded (0 used)")
    if notes.get("resumed"):
        assumptions.append("session was resumed after a reload/logout; time offline is included in duration")
    return SessionGPH(session_id, s["character_id"], s["zone"], round(hours, 3), raw, value,
                      round(priced_units / total_units, 3), vendor, fees, s["consumables_cost"], net,
                      round(raw / hours), round((raw + value) / hours), round(net / hours), None,
                      _category(repo, items), unpriced, min(stamps) if stamps else None, assumptions)


def rankings(repo: SQLiteRepository, prices: PriceProvider, *, fee_model: FeeModel, house_type: str = "faction",
             character_level: int | None = None) -> dict:
    """Rank zones by the MEDIAN observed net GPH across sessions (n shown)."""
    sessions = repo.query("SELECT s.session_id, s.zone, c.level FROM farming_session s "
                          "LEFT JOIN character c USING (character_id) WHERE s.ended_at IS NOT NULL")
    by_zone: dict[str, list[SessionGPH]] = {}
    for row in sessions:
        try:
            g = session_gph(repo, row["session_id"], prices, fee_model=fee_model, house_type=house_type)
        except ValueError:
            continue
        g.__dict__["level"] = row["level"]
        by_zone.setdefault(g.zone or "unknown", []).append(g)
    zones = []
    for zone, gs in by_zone.items():
        zones.append({
            "zone": zone, "sessions": len(gs), "hours": round(sum(g.hours for g in gs), 2),
            "median_net_gph": round(median(g.gph_net_estimated for g in gs)),
            "median_raw_gph": round(median(g.gph_raw for g in gs)),
            "category": max({g.category for g in gs}, key=lambda c: sum(1 for g in gs if g.category == c)),
            "levels": sorted({g.__dict__["level"] for g in gs if g.__dict__.get("level")}),
            "evidence": "observed" if len(gs) >= 3 else "observed (few sessions)",
            "data_as_of": max((g.data_as_of or 0) for g in gs) or None,
        })
    zones.sort(key=lambda z: -z["median_net_gph"])

    def band(lo: int, hi: int) -> list[dict]:
        return [z for z in zones if z["levels"] and min(z["levels"]) >= lo and max(z["levels"]) <= hi]

    return {
        "highest_gph": zones[:20],
        "low_level": band(1, 29), "mid_level": band(30, 49), "level_60": band(60, 60),
        "cloth": [z for z in zones if z["category"] == "cloth"],
        "profession_materials": [z for z in zones if z["category"] in ("herb", "metal_stone", "leather", "elemental")],
        "raw_gold": sorted(zones, key=lambda z: -z["median_raw_gph"])[:20],
        "note": "Rankings use only your recorded sessions. Zones without sessions are not ranked.",
    }


def theoretical_gph(repo: SQLiteRepository, *, npc_ids: list[int], kills_per_hour: float, prices: PriceProvider,
                    fee_model: FeeModel, house_type: str = "faction", min_sample: int = 30) -> dict:
    """ESTIMATE from verified drop data. kills_per_hour is the user's assumption (required)."""
    if kills_per_hour <= 0:
        raise ValueError("kills_per_hour must be provided by the user and > 0")
    rows = repo.query(f"SELECT * FROM loot_table_entry WHERE npc_id IN ({','.join('?' * len(npc_ids))})", npc_ids)
    lines, gross, fees, vendor_total, skipped = [], 0, 0, 0, []
    from ..fees import cut_rate as _cut_rate
    cut = _cut_rate(house_type, fee_model)
    vendor = {i: (v or {}).get("vendor_sell") for i, v in repo.items({r["item_id"] for r in rows}).items()} if rows else {}
    unknown_qty = False
    for r in rows:
        if r["drop_rate"] is None or (r["sample_size"] or 0) < min_sample:
            skipped.append({"item_id": r["item_id"], "reason": f"sample {r['sample_size']} < {min_sample}"})
            continue
        pp = prices.price(r["item_id"])
        vend = vendor.get(r["item_id"]) or 0
        if pp is None and not vend:
            skipped.append({"item_id": r["item_id"], "reason": "no trusted price"})
            continue
        # ENG-012: items per drop (stack size), and the better of the AH (after the cut) and a vendor
        qty = r["avg_quantity"] if (r["avg_quantity"] or 0) > 0 else 1.0
        if not (r["avg_quantity"] or 0) > 0:
            unknown_qty = True
        per_hour = r["drop_rate"] * kills_per_hour * qty
        ah_net = pp.value * (1 - cut) if pp else None
        if ah_net is not None and ah_net >= vend:
            v = round(per_hour * pp.value)
            gross += v
            fees += ah_cut(v, house_type, fee_model)[0]
            how = "auction"
        else:
            v = round(per_hour * vend)
            vendor_total += v
            how = "vendor"
        lines.append({"item_id": r["item_id"], "drop_rate": r["drop_rate"], "sample": r["sample_size"],
                      "tier": r["verification"], "avg_quantity": round(qty, 3), "per_hour": round(per_hour, 2),
                      "value_per_hour": v, "sold_to": how})
    return {"estimate": True, "gross_gph": gross + vendor_total, "net_gph": gross - fees + vendor_total,
            "vendor_gph": vendor_total, "lines": lines, "skipped": skipped,
            "assumptions": [f"{kills_per_hour} kills/hour (your input)", "drop rate = drops per loot window (Everloot)",
                            "items per drop from the loot data" + ("; 1 where unknown" if unknown_qty else ""),
                            "each item at the better of the AH (after the cut) and a vendor",
                            "excludes coin drops and consumables", "assumes everything sells at market value"]}


# ── route planner ──────────────────────────────────────────────────────────
def plan_route(points: list[tuple[float, float]], *, map_width_yards: float | None = None,
               map_height_yards: float | None = None, speed_yards_per_s: float | None = None) -> dict:
    """Closed tour through points (map % coordinates 0-100): nearest neighbour + 2-opt.
    Distance/time in yards and minutes only if the caller supplies map size and speed."""
    n = len(points)
    if n == 0:
        return {"order": [], "distance_map_units": 0, "distance_yards": None, "minutes_per_loop": None}
    sx = (map_width_yards or 100) / 100
    sy = (map_height_yards or 100) / 100

    def d(i: int, j: int) -> float:
        return math.hypot((points[i][0] - points[j][0]) * sx, (points[i][1] - points[j][1]) * sy)

    order, left = [0], set(range(1, n))
    while left:
        last = order[-1]
        nxt = min(left, key=lambda j: d(last, j))
        order.append(nxt)
        left.remove(nxt)
    improved = True
    while improved and n > 3:
        improved = False
        for i in range(1, n - 1):
            for k in range(i + 1, n):
                a, b = order[i - 1], order[i]
                c, e = order[k], order[(k + 1) % n]
                if d(a, c) + d(b, e) < d(a, b) + d(c, e) - 1e-9:
                    order[i:k + 1] = reversed(order[i:k + 1])
                    improved = True
    length = sum(d(order[i], order[(i + 1) % n]) for i in range(n))
    has_scale = map_width_yards is not None and map_height_yards is not None
    return {
        "order": order,
        "distance_map_units": round(length, 2) if not has_scale else None,
        "distance_yards": round(length) if has_scale else None,
        "minutes_per_loop": round(length / speed_yards_per_s / 60, 1) if has_scale and speed_yards_per_s else None,
        "assumptions": [] if has_scale else ["map size unknown: distance in map-percent units, no time estimate"],
    }


def route_stops(points: list[dict], order: list[int], *, map_width_yards: float | None = None,
                map_height_yards: float | None = None, max_stops: int = 30) -> list[dict]:
    """Turn a tour through many spots into a short list of stops to walk to (in tour order).

    Consecutive spots closer than a radius are merged into one stop at their centre; the radius
    grows until there are at most `max_stops`. Each stop says how many spots it covers and what's
    there, so "go to stop 4" means "work the spots around here". Coordinates stay map % (0-100)."""
    if not order:
        return []
    sx = (map_width_yards or 100) / 100
    sy = (map_height_yards or 100) / 100
    seq = [points[i] for i in order]

    def build(radius: float) -> list[dict]:
        stops, cur = [], None
        for p in seq:
            if cur and math.hypot((p["x"] - cur["x"]) * sx, (p["y"] - cur["y"]) * sy) <= radius:
                cur["_pts"].append(p)
                k = len(cur["_pts"])
                cur["x"] += (p["x"] - cur["x"]) / k
                cur["y"] += (p["y"] - cur["y"]) / k
            else:
                cur = {"x": p["x"], "y": p["y"], "_pts": [p]}
                stops.append(cur)
        # neighbouring stops that ended up close together (e.g. the tour clipped a patch twice): one stop
        merged = []
        for st in stops:
            prev = merged[-1] if merged else None
            if prev and math.hypot((st["x"] - prev["x"]) * sx, (st["y"] - prev["y"]) * sy) <= radius:
                k1, k2 = len(prev["_pts"]), len(st["_pts"])
                prev["x"] = (prev["x"] * k1 + st["x"] * k2) / (k1 + k2)
                prev["y"] = (prev["y"] * k1 + st["y"] * k2) / (k1 + k2)
                prev["_pts"] += st["_pts"]
            else:
                merged.append(st)
        stops = merged
        # a loop: the last stop may sit on top of the first
        if len(stops) > 2 and math.hypot((stops[-1]["x"] - stops[0]["x"]) * sx, (stops[-1]["y"] - stops[0]["y"]) * sy) <= radius:
            stops[0]["_pts"] += stops.pop()["_pts"]
        return stops

    radius = 80.0 if map_width_yards else 3.5          # yards (about a gathering patch), or map % if size unknown
    stops = build(radius)
    while len(stops) > max_stops:
        radius *= 1.3
        stops = build(radius)
    out = []
    for i, s in enumerate(stops, 1):
        names: dict[str, int] = {}
        for p in s["_pts"]:
            nm = p.get("name") or ("node" if p.get("kind") == "object" else "mob")
            names[nm] = names.get(nm, 0) + 1
        what = ", ".join(n for n, _ in sorted(names.items(), key=lambda kv: -kv[1])[:2])
        out.append({"n": i, "x": round(s["x"], 1), "y": round(s["y"], 1), "spots": len(s["_pts"]), "what": what})
    return out

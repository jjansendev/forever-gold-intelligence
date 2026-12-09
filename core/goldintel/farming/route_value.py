"""What a farming route is worth: the materials each mob/node drops, their value, and an estimate
of gold per loop and per hour.

Inputs and where they come from (nothing is invented):
- Drop rates: your own loot windows recorded by the addon ('addon:your-loot', with average stack
  size) and Everloot's player-reported rates ('everloot:...', drops per loot window, no stack size).
  The source with the larger sample is used; when that is Everloot, the stack size comes from your
  own loot of the same item from the same source if you have 10+ loot windows of it.
- Item value: the higher of what it sells for on the AH after the cut (the sell quote: current market value,
  else the lower of the 30-day median and the last price seen) and what a vendor pays. Items with neither
  are UNPRICED: listed with unit_value None (`priced` False), left out of every total, and counted
  (`unpriced`, `unpriced_items`): unknown is never shown as 0 (GF-13).
- Time per loop: travel (route length / your speed) + your seconds per gather or kill.
- Coin: the coins you looted from each mob (addon, your share in groups) over every corpse you
  looted, coins or not. Everloot has no coin data, so mobs you haven't looted have none.
Unknowns that are stated, not guessed: respawn timers, competition from other players, and stack
sizes when only Everloot data exists (counted as 1).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from ..crafting.valuation import PricePoint, SellQuoteProvider
from ..db.repository import SQLiteRepository
from ..fees import FeeModel

MIN_SAMPLE = 10          # loot windows before a rate is used for valuation
MIN_COIN_KILLS = 5       # looted corpses before average coin is used (coin varies less than drops)


@dataclass
class Drop:
    item_id: int
    rate: float              # share of loot windows containing the item
    avg_qty: float | None    # per drop; None = unknown
    sample: int
    source: str


def drop_tables(repo: SQLiteRepository, refs: list[tuple[str, int]]) -> dict[tuple[str, int], list[Drop]]:
    """All drop data for the given (kind, id) sources: per source, per item, the best-sampled entry."""
    if not refs:
        return {}
    npcs = [i for k, i in refs if k == "npc"]
    objs = [i for k, i in refs if k == "object"]
    rows = []
    for col, ids in (("npc_id", npcs), ("object_id", objs)):
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows += repo.query(f"SELECT * FROM loot_table_entry WHERE {col} IN ({','.join('?' * len(chunk))}) "
                               "AND drop_rate IS NOT NULL", chunk)
    best: dict[tuple[str, int], dict[int, Drop]] = defaultdict(dict)
    qty: dict[tuple, tuple[float, int]] = {}         # (source key, item) -> (avg stack, loot windows) from your loot
    for r in rows:
        key = ("npc", r["npc_id"]) if r["npc_id"] is not None else ("object", r["object_id"])
        d = Drop(r["item_id"], float(r["drop_rate"]), r["avg_quantity"], int(r["sample_size"] or 0),
                 "your loot" if str(r["source"]).startswith("addon") else "Everloot")
        if d.avg_qty and d.sample >= MIN_SAMPLE:
            qty[(key, d.item_id)] = (d.avg_qty, d.sample)
        cur = best[key].get(d.item_id)
        if cur is None or d.sample > cur.sample:
            best[key][d.item_id] = d
    # Everloot's rate (bigger sample) has no stack size; your own loot of the same item from the same
    # source measured one: use it rather than counting 1 per drop
    for key, items in best.items():
        for iid, d in items.items():
            if d.avg_qty is None and (key, iid) in qty:
                items[iid] = Drop(d.item_id, d.rate, qty[(key, iid)][0], d.sample,
                                  f"{d.source} (stack size from your loot, n={qty[(key, iid)][1]})")
    return {k: sorted(v.values(), key=lambda d: -d.rate) for k, v in best.items()}


def coin_table(repo: SQLiteRepository, refs: list[tuple[str, int]]) -> dict[tuple[str, int], dict]:
    """Average coin per kill for the given mobs: {("npc", id): {"kills", "copper", "avg"}}."""
    ids = [i for k, i in refs if k == "npc"]
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in repo.query(f"SELECT npc_id, SUM(kills) kills, SUM(copper) copper FROM npc_coin "
                            f"WHERE npc_id IN ({','.join('?' * len(chunk))}) GROUP BY npc_id", chunk):
            if r["kills"]:
                out[("npc", r["npc_id"])] = {"kills": r["kills"], "copper": r["copper"],
                                             "avg": r["copper"] / r["kills"]}
    return out


class ItemValuer:
    def __init__(self, repo, history, market_id: str | None, now: int, fee_model: FeeModel, house_type: str) -> None:
        self.repo, self.fm, self.ht = repo, fee_model, house_type
        # the sell quote (GB-028, GI-002): live with the 5x-median guard; when not live, min(median, last seen
        # <= 14 d), flagged stale. Never the plain median of a falling market.
        self.cur = SellQuoteProvider(history, market_id, now, allow_stale=True) if market_id else None
        self.cache: dict[int, dict] = {}

    def value(self, item_id: int) -> dict:
        if item_id in self.cache:
            return self.cache[item_id]
        pp: PricePoint | None = None
        if self.cur:
            pp = self.cur.price(item_id)
        info = self.repo.items([item_id]).get(item_id) or {}
        from ..fees import cut_rate as _cut_rate
        cut = _cut_rate(self.ht, self.fm)
        ah_net = int(pp.value * (1 - cut)) if pp else None
        vendor = info.get("vendor_sell") or None
        if ah_net is not None and (vendor is None or ah_net >= vendor):
            word = {"current_market": "now", "last_seen": "last seen"}.get(pp.method, "30-day median")
            out = {"unit": ah_net, "basis": f"AH {word} after {cut:.0%} cut", "observed_at": pp.observed_at}
        elif vendor:
            out = {"unit": int(vendor), "basis": "vendor", "observed_at": None}
        else:
            # unknown, not worth 0: "unit" stays 0 only as the amount older callers add; `priced` False is the truth
            out = {"unit": 0, "basis": "no price yet", "observed_at": None}
        out.update(name=info.get("name"), quality=info.get("quality"), ah_gross=pp.value if pp else None,
                   priced=out["basis"] != "no price yet")
        self.cache[item_id] = out
        return out


def visit_value(drops: list[Drop], valuer: ItemValuer, coin: dict | None = None) -> dict:
    """Expected value of one kill/gather of a source (items + coin), and its material list."""
    lines, total, unknown_qty, low_sample, unpriced = [], 0.0, False, False, 0
    unpriced_ids: list[int] = []
    coin_out = None
    if coin and coin.get("kills"):
        used = coin["kills"] >= MIN_COIN_KILLS
        coin_out = {"avg": round(coin["avg"], 1), "kills": coin["kills"], "used": used, "source": "your loot"}
        if used:
            total += coin["avg"]
        else:
            low_sample = True
    for d in drops:
        v = valuer.value(d.item_id)
        qty = d.avg_qty if d.avg_qty else 1.0
        unknown_qty |= d.avg_qty is None
        usable = d.sample >= MIN_SAMPLE
        low_sample |= not usable
        priced = v.get("priced", v["unit"] != 0)
        if not priced:                       # no AH price and no vendor price: unknown, excluded and counted
            unpriced += 1
            unpriced_ids.append(d.item_id)
            exp = None
        else:
            exp = d.rate * qty * v["unit"] if usable else 0.0      # 0.0: priced but not counted (`used` False)
            total += exp
        lines.append({"item_id": d.item_id, "name": v["name"], "quality": v["quality"], "rate": round(d.rate, 4),
                      "avg_qty": round(d.avg_qty, 2) if d.avg_qty else None, "sample": d.sample, "source": d.source,
                      "unit_value": v["unit"] if priced else None, "value_basis": v["basis"],
                      "expected_value": round(exp, 1) if exp is not None else None,
                      "used": usable and priced, "priced": priced})
    return {"value": round(total, 1), "materials": lines, "unknown_qty": unknown_qty, "low_sample": low_sample,
            "unpriced": unpriced, "unpriced_items": unpriced_ids, "value_complete": not unpriced,
            "has_data": bool(drops) or coin_out is not None, "coin": coin_out,
            "counted": any(m["used"] for m in lines) or bool(coin_out and coin_out["used"])}


def evaluate(points: list[dict], route: dict, tables: dict, valuer: ItemValuer, *, gather_s: float | None,
             kill_s: float | None, speed: float | None, names: dict, coins: dict | None = None) -> dict:
    """Estimate per loop and per hour for a planned route."""
    per_source: dict[tuple[str, int], dict] = {}
    spots: dict[tuple[str, int], int] = defaultdict(int)
    for p in points:
        spots[(p["kind"], p["ref_id"])] += 1
    for key in spots:
        per_source[key] = visit_value(tables.get(key, []), valuer, (coins or {}).get(key))
    loop_value = sum(per_source[k]["value"] * n for k, n in spots.items())

    materials: dict[int, dict] = {}
    for key, n in spots.items():
        for m in per_source[key]["materials"]:
            agg = materials.setdefault(m["item_id"], {**{k: m[k] for k in ("item_id", "name", "quality", "unit_value",
                                                                           "value_basis")},
                                                      "per_loop_qty": 0.0, "per_loop_value": 0.0, "from": []})
            agg["priced"] = m["priced"]
            if m["used"]:
                agg["per_loop_qty"] += m["rate"] * (m["avg_qty"] or 1) * n
                agg["per_loop_value"] += m["expected_value"] * n
            agg["from"].append(f"{names.get(key) or key[0] + ' ' + str(key[1])} ({m['rate']:.0%}, {m['source']}, "
                               f"n={m['sample']})")

    coin_loop = sum(per_source[k]["coin"]["avg"] * n for k, n in spots.items()
                    if per_source[k]["coin"] and per_source[k]["coin"]["used"])
    notes, minutes = [], None
    travel_min = None
    if route.get("distance_yards") and speed:
        travel_min = route["distance_yards"] / speed / 60
    action_s = 0.0
    missing_action = []
    for (kind, _), n in spots.items():
        s = gather_s if kind == "object" else kill_s
        if s is None:
            missing_action.append("gather" if kind == "object" else "kill")
        else:
            action_s += s * n
    if travel_min is not None and not missing_action:
        minutes = travel_min + action_s / 60
    elif travel_min is None:
        notes.append("enter your speed (run ≈ 7 yd/s) for a per-hour estimate" if route.get("distance_yards")
                     else "enter map size (or wait for Everloot map bounds) and your speed for a per-hour estimate")
    else:
        notes.append(f"enter seconds per {' and '.join(sorted(set(missing_action)))} for a per-hour estimate")

    if any(v["unknown_qty"] for v in per_source.values()):
        notes.append("stack size per drop unknown for Everloot-only items (counted as 1; real yields are often higher)")
    if any(v["low_sample"] for v in per_source.values()):
        notes.append(f"drop rates from fewer than {MIN_SAMPLE} loot windows (coin from fewer than "
                     f"{MIN_COIN_KILLS} kills) are shown but not counted")
    unpriced_items = sorted({i for v in per_source.values() for i in v["unpriced_items"]})
    if unpriced_items:
        notes.append(f"{len(unpriced_items)} item type(s) have no AH or vendor price: left out of the totals "
                     "(unknown, not counted as 0), so the value is a lower bound")
    no_data = [names.get(k) or f"{k[0]} {k[1]}" for k, v in per_source.items() if not v["has_data"]]
    if no_data:
        notes.append(f"no drop data yet for: {', '.join(no_data[:5])}{'…' if len(no_data) > 5 else ''}")
    notes += ["assumes every spot has a spawn when you arrive (respawn times are unknown)",
              "other players gathering the same spots lower the real yield",
              "coin is your average per kill from your own looting; mobs you haven't looted have none",
              "assumes everything sells at the value shown; large quantities can push AH prices down"]
    gph = round(loop_value * 60 / minutes) if minutes else None
    return {
        "estimate": True,
        "loop_value": round(loop_value),
        "coin_per_loop": round(coin_loop),
        "loop_minutes": round(minutes, 1) if minutes else None,
        "travel_minutes": round(travel_min, 1) if travel_min is not None else None,
        "action_minutes": round(action_s / 60, 1) if not missing_action else None,
        "gold_per_hour": gph,
        # the same number under its honest name: THEORETICAL (drop rates x prices, as if every spot has a spawn
        # and everything sells at the value shown). Realised gold per hour is farming/realized.py's.
        "gph_theoretical": gph,
        "gph_label": "theoretical: expected drops x current values, if every spot has a spawn and everything sells",
        "gph_basis": "theoretical",
        "unpriced_items": unpriced_items, "unpriced_count": len(unpriced_items),
        "value_complete": not unpriced_items,
        "materials": sorted(materials.values(), key=lambda m: -m["per_loop_value"]),
        "sources": [{"kind": k[0], "ref_id": k[1], "name": names.get(k), "spots": n,
                     "value_per_visit": per_source[k]["value"], "coin": per_source[k]["coin"]}
                    for k, n in spots.items()],
        "notes": notes,
    }

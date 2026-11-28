"""Content events: stockpile ahead of raid unlocks and patches, then measure what really happened;
and recurring calendar events (the weekly fishing tournament, the monthly Darkmoon Faire), where the
price pattern around past occurrences is measured directly: buy on the cheap days, sell before.

Before an event: for every item in the event's categories at your house, what stocking a few days of
post-launch sales costs now (walking today's cheapest listings), the rise needed to break even after
the AH cut, and the profit if prices settle a chosen percentage above their usual (30-day median)
level. The percentage is YOUR scenario: Forever has no earlier raid launch to learn it from.

After an event: the measured change per item and per category (median daily market value in the 7
days from the event vs the 7 days before), so the next event's scenario can use real numbers.
"""
from __future__ import annotations

import math
import re
from statistics import median

DAY_MS = 86_400_000

# Item class/subclass ids of the client (class 0 = consumables, 7 = trade goods).
CATEGORIES: dict[str, dict] = {
    "raid_consumables": {
        "label": "Raid consumables (flasks, elixirs, potions, food, weapon oils and stones, bandages)",
        "classes": {(0, 1), (0, 2), (0, 3), (0, 5), (0, 6), (0, 7)},
        "names": re.compile(r"\b(flask|elixir|potion|oil|sharpening stone|weightstone|bandage|juju|scroll of)\b", re.I),
    },
    "consumable_mats": {
        "label": "Materials for those consumables (herbs, fish, meat, cloth...) from known recipes",
        "classes": set(), "names": None,
    },
    # Names from warcraft.wiki.gg "Forever fishing techniques" (poles and lures in Forever).
    "fishing_gear": {
        "label": "Fishing poles and lures",
        "list": {"Fishing Pole", "Strong Fishing Pole", "Big Iron Fishing Pole", "Shiny Bauble", "Nightcrawlers",
                 "Aquadynamic Fish Lens", "Bright Baubles", "Flesh Eating Worm", "Aquadynamic Fish Attractor"},
    },
    # Classic's Darkmoon Faire ticket turn-ins (Forever's faire is reported largely unchanged): beast
    # drops, engineering and leatherworking items. Blacksmithing turn-ins are not listed yet.
    "darkmoon_turnins": {
        "label": "Darkmoon Faire ticket turn-ins",
        "list": {"Small Furry Paw", "Torn Bear Pelt", "Soft Bushy Tail", "Vibrant Plume", "Evil Bat Eye",
                 "Glowing Scorpid Blood", "Copper Modulator", "Whirring Bronze Gizmo", "Green Fireworks",
                 "Mechanical Repair Kit", "Thorium Widget", "Embossed Leather Boots", "Toughened Leather Armor",
                 "Barbaric Harness", "Turtle Scale Leggings"},
    },
}

BUILT_IN = [
    {"key": "stv-fishing-weekly", "name": "Stranglethorn Fishing Extravaganza (Sundays 2-4 pm realm time)",
     "day": 20765, "recurs": "weekly:6", "categories": "fishing_gear",
     "note": "Weekly fishing tournament in Booty Bay; needs fishing skill 225 in Forever.",
     "source": "method.gg / lfcarry.com WoW Forever fishing tournament guides; Blizzard support article 44811"},
    {"key": "darkmoon-faire-monthly", "name": "Darkmoon Faire (a week from the Monday after the month's first Saturday)",
     "day": 20766, "recurs": "dmf", "categories": "darkmoon_turnins",
     "note": "Alternates Elwynn Forest and Mulgore. First faire Nov 9 2026 (Elwynn); next Dec 7 (Mulgore).",
     "source": "kami-labs.fr, lfcarry.com, warcrafttavern.com WoW Forever Darkmoon Faire guides"},
    {"key": "forever-raids-2026-12-09", "name": "Raids unlock: Barrow Deeps, Hyjal Summit, Onyxia's Lair",
     "day": 20796, "categories": "raid_consumables,consumable_mats",
     "note": "Three level-60 raids (10, 20 and 40 players) open at once, weekly resets.",
     "source": "Blizzard: news.blizzard.com/en-us/article/24303862 (BlizzCon 2026 Forever panel recap)"},
]


def seed(repo, now: int) -> None:
    for e in BUILT_IN:
        repo.conn.execute("INSERT OR IGNORE INTO content_event (key, name, day, categories, note, source, created_at, recurs) "
                          "VALUES (?,?,?,?,?,?,?,?)", (e["key"], e["name"], e["day"], e["categories"], e["note"],
                                                       e["source"], now, e.get("recurs")))
    repo.commit()


def is_raid_consumable(i: dict) -> bool:
    rc = CATEGORIES["raid_consumables"]
    if (i.get("class_id"), i.get("subclass_id")) in rc["classes"]:
        return True
    return i.get("class_id") in (None, 0) and bool(i.get("name")) and bool(rc["names"].search(i["name"]))


def classify(repo, item_ids: list[int], wanted: set[str]) -> dict[int, str]:
    """item_id -> category key, for the wanted categories. Materials come from known recipes that make
    a raid consumable; vendor-sold materials (vials, spices) are left out: unlimited stock doesn't spike."""
    info = repo.items(item_ids)
    out: dict[int, str] = {}
    if "raid_consumables" in wanted:
        out.update({iid: "raid_consumables" for iid in item_ids if is_raid_consumable(info.get(iid) or {})})
    lists = {c: CATEGORIES[c]["list"] for c in wanted if CATEGORIES.get(c, {}).get("list")}
    if lists:
        vendor = set(repo.vendor_buy_prices())
        low = {c: {n.lower() for n in names} for c, names in lists.items()}
        for iid in item_ids:
            nm = ((info.get(iid) or {}).get("name") or "").lower()
            for c, names in low.items():
                if nm in names and iid not in vendor:
                    out[iid] = c
    if "consumable_mats" in wanted:
        recipes = repo.recipes()
        outs = repo.items({o.item_id for r in recipes for o in r.outputs})
        makers = [r for r in recipes if any(is_raid_consumable(outs.get(o.item_id) or {}) for o in r.outputs)]
        vendor = set(repo.vendor_buy_prices())
        mats = {g.item_id for r in makers for g in r.reagents} - vendor
        for iid in item_ids:
            if iid in mats and iid not in out:
                out[iid] = "consumable_mats"
    return out


def walk(listings, units: int) -> tuple[int, int]:
    """(units bought, cost) taking the cheapest listings first."""
    got = cost = 0
    for l in sorted(listings, key=lambda l: l.unit):
        if got >= units:
            break
        take = min(l.quantity, units - got)
        got += take
        cost += take * l.unit
    return got, cost


def measured(repo, market_id: str, item_key: str, day: int, today: int, window: int = 7) -> dict | None:
    """Median daily market value in the `window` days from the event vs the `window` days before."""
    rows = repo.query("SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? "
                      "AND market_value IS NOT NULL", (market_id, item_key, day - window, min(today, day + window - 1)))
    before = [r["market_value"] for r in rows if r["day"] < day]
    after = [r["market_value"] for r in rows if r["day"] >= day]
    if len(before) < 3 or not after:
        return None
    b, a = median(before), median(after)
    return {"before": round(b), "after": round(a), "change": round(a / b - 1, 4), "days_after": len(after)}


def plan(svc, market_id: str, event_id: int, rise: float = 0.2, stock_days: float = 7, limit: int = 400) -> dict:
    """Stockpile plan before the event, measured results after it (both when the event is under way)."""
    from .market.analysis import analyse_item, current_listings
    from .fees import cut_rate
    repo = svc.repo
    ev = repo.one("SELECT * FROM content_event WHERE event_id=?", (event_id,))
    if ev is None:
        raise KeyError("no such event")
    if ev["recurs"]:
        return recurring_plan(svc, market_id, dict(ev))
    now = svc.clock()
    today = now // DAY_MS
    cut = cut_rate(svc.house_type(market_id))
    wanted = set(ev["categories"].split(","))
    keys = [int(r["item_key"]) for r in repo.query(
        "SELECT item_key, AVG(units_listed) u FROM price_daily WHERE market_id=? AND day>=? AND instr(item_key,'|')=0 "
        "GROUP BY item_key ORDER BY u DESC LIMIT ?", (market_id, today - 30, limit * 5))]
    cats = classify(repo, keys, wanted)
    names = svc.names([str(i) for i in cats])
    rows, skipped = [], {}
    started = today >= ev["day"]
    for iid, cat in cats.items():
        k = str(iid)
        a = analyse_item(repo, svc.h, market_id, k, now, names.get(k))
        row = {"item_id": iid, "name": a.name, "category": cat, "market_value": a.market_value if a.live else None,
               "median_30d": a.hist_median_30d, "units_listed": a.units, "demand_per_day": a.demand.get("units_per_day"),
               "days_of_history": a.days_of_history, "data_as_of": a.observed_at}
        res = measured(repo, market_id, k, ev["day"], today) if started else None
        if res:
            row["measured"] = res
        if not started:
            base = a.hist_median_30d
            dpd = a.demand.get("units_per_day")
            if not base or not a.live or a.observed_at is None:
                skipped["no current price or history"] = skipped.get("no current price or history", 0) + 1
                continue
            if a.days_of_history < 7:
                # a "usual" price from a couple of days isn't usual: shown, but not planned on
                row["provisional"] = True
                skipped[f"under 7 days of history (have {a.days_of_history})"] = \
                    skipped.get(f"under 7 days of history (have {a.days_of_history})", 0) + 1
                rows.append(row)
                continue
            if not dpd or dpd < 0.5:
                skipped["sells too slowly to plan around"] = skipped.get("sells too slowly to plan around", 0) + 1
                continue
            from .market.demand import share as _share
            from .market.demand import sizing as _sizing
            # sized on the low end of the demand range like every other plan (GI-093), not the mean
            size_v = _sizing(a.demand) or 0
            if size_v <= 0:
                skipped["sells too slowly to plan around"] = skipped.get("sells too slowly to plan around", 0) + 1
                continue
            want = max(1, math.ceil(size_v * _share(a.demand) * stock_days))
            got, cost = walk(current_listings(repo, market_id, k, a.observed_at), want)
            if not got:
                skipped["nothing listed"] = skipped.get("nothing listed", 0) + 1
                continue
            avg = cost / got
            breakeven = avg / (1 - cut)
            target = base * (1 + rise)
            row.update(stock_units=got, wanted_units=want, cost=cost, avg_cost=round(avg),
                       now_vs_usual=round(avg / base - 1, 4), breakeven_price=round(breakeven),
                       breakeven_rise=round(breakeven / base - 1, 4), scenario_price=round(target),
                       scenario_profit=round(target * (1 - cut) * got - cost))
        rows.append(row)
    if not started:
        rows.sort(key=lambda r: -(r.get("scenario_profit") or -1e18))
    else:
        rows.sort(key=lambda r: -((r.get("measured") or {}).get("change") or -9))
    by_cat = {}
    for c in wanted:
        ch = [r["measured"]["change"] for r in rows if r["category"] == c and r.get("measured")]
        by_cat[c] = {"label": CATEGORIES[c]["label"], "items": sum(1 for r in rows if r["category"] == c),
                     "measured_items": len(ch), "median_change": round(median(ch), 4) if ch else None}
    stock = [r for r in rows if r.get("scenario_profit") is not None and r["scenario_profit"] > 0]
    return {"event": dict(ev), "days_until": ev["day"] - today, "started": started, "cut_rate": cut,
            "rise": rise, "stock_days": stock_days, "items": rows, "categories": by_cat,
            "skipped": [{"reason": r, "count": n} for r, n in sorted(skipped.items(), key=lambda x: -x[1])],
            "totals": {"cost": sum(r["cost"] for r in stock), "profit": sum(r["scenario_profit"] for r in stock),
                       "items": len(stock)},
            "assumptions": [f"after the event the item trades {rise:.0%} above its 30-day median (your scenario, not a forecast)",
                            f"you can sell {stock_days:g} days of stock at 25% of today's sales pace (sales usually rise with raids; "
                            "this doesn't assume they do)",
                            f"the {cut:.0%} AH cut; deposits excluded", "others stockpile too: prices may rise before the event and fall after"]}


# ── recurring events ─────────────────────────────────────────────────────────
def dmf_start(year: int, month: int) -> int:
    """Darkmoon Faire opening day (UTC epoch day): the Monday after the month's first Saturday."""
    import datetime as dt
    d = dt.date(year, month, 1)
    first_sat = d + dt.timedelta(days=(5 - d.weekday()) % 7)
    return (first_sat + dt.timedelta(days=2) - dt.date(1970, 1, 1)).days


def occurrences(ev: dict, day_from: int, day_to: int) -> list[int]:
    """Start days of an event in [day_from, day_to]."""
    import datetime as dt
    rec = ev.get("recurs")
    if not rec:
        return [ev["day"]] if day_from <= ev["day"] <= day_to else []
    if rec.startswith("weekly:"):
        wd = int(rec.split(":")[1])
        epoch = dt.date(1970, 1, 1)
        out, d = [], day_from
        while d <= day_to:
            if (epoch + dt.timedelta(days=d)).weekday() == wd and d >= ev["day"]:
                out.append(d)
            d += 1
        return out
    if rec == "dmf":
        a = dt.date(1970, 1, 1) + dt.timedelta(days=day_from - 40)
        out, y, m = [], a.year, a.month
        while True:
            s = dmf_start(y, m)
            if s > day_to:
                break
            if s >= max(day_from, ev["day"]):
                out.append(s)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out
    return []


def next_occurrence(ev: dict, today: int) -> int | None:
    nxt = occurrences(ev, today, today + 400)
    return nxt[0] if nxt else None


def cycle_profile(repo, market_id: str, item_key: str, ev: dict, today: int, before: int, after: int,
                  lookback: int = 90) -> dict | None:
    """Price around past occurrences: for each day offset from -before to +after, the average of the
    item's daily market value divided by its median over the whole window. Needs 2+ observed cycles."""
    occ = [o for o in occurrences(ev, today - lookback, today) if o - before >= today - lookback]
    if not occ:
        return None
    rows = {r["day"]: r["market_value"] for r in repo.query(
        "SELECT day, market_value FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? "
        "AND market_value IS NOT NULL", (market_id, item_key, today - lookback, today))}
    if len(rows) < 7:
        return None
    base = median(rows.values())
    by_off: dict[int, list[float]] = {}
    cycles = 0
    for o in occ:
        got = False
        for off in range(-before, after + 1):
            v = rows.get(o + off)
            if v:
                by_off.setdefault(off, []).append(v / base)
                got = True
        cycles += got
    rel = {off: sum(v) / len(v) for off, v in by_off.items() if len(v) >= 2}
    if len(rel) < 3 or cycles < 2:
        return {"cycles": cycles, "offsets": {}, "base": round(base)}
    pre = {o: v for o, v in rel.items() if o <= 0}
    buy = min(pre, key=pre.get) if pre else None
    sell = max((o for o in pre if buy is None or o > buy), key=pre.get, default=None)
    spread = (pre[sell] / pre[buy] - 1) if buy is not None and sell is not None else None
    return {"cycles": cycles, "base": round(base), "offsets": {o: round(v, 4) for o, v in sorted(rel.items())},
            "buy_offset": buy, "sell_offset": sell, "spread": round(spread, 4) if spread is not None else None}


def recurring_plan(svc, market_id: str, ev: dict, limit: int = 400) -> dict:
    from .market.analysis import analyse_item
    from .fees import cut_rate
    repo = svc.repo
    now = svc.clock()
    today = now // DAY_MS
    cut = cut_rate(svc.house_type(market_id))
    before, after = (6, 0) if ev["recurs"].startswith("weekly") else (14, 6)
    wanted = set(ev["categories"].split(","))
    keys = [int(r["item_key"]) for r in repo.query(
        "SELECT DISTINCT item_key FROM price_daily WHERE market_id=? AND day>=? AND instr(item_key,'|')=0",
        (market_id, today - 90))]
    cats = classify(repo, keys, wanted)
    names = svc.names([str(i) for i in cats])
    nxt = next_occurrence(ev, today)
    rows = []
    for iid, cat in cats.items():
        k = str(iid)
        a = analyse_item(repo, svc.h, market_id, k, now, names.get(k))
        prof = cycle_profile(repo, market_id, k, ev, today, before, after)
        row = {"item_id": iid, "name": a.name, "category": cat, "market_value": a.market_value if a.live else None,
               "median_30d": a.hist_median_30d, "units_listed": a.units, "demand_per_day": a.demand.get("units_per_day"),
               "profile": prof, "data_as_of": a.observed_at}
        if prof and prof.get("spread") is not None:
            row["net_spread"] = round((1 + prof["spread"]) * (1 - cut) - 1, 4)
            if nxt is not None:
                row["buy_on"] = nxt + prof["buy_offset"] if nxt + prof["buy_offset"] >= today else None
                row["sell_on"] = nxt + prof["sell_offset"]
        rows.append(row)
    rows.sort(key=lambda r: -(r.get("net_spread") if r.get("net_spread") is not None else -9))
    return {"event": dict(ev), "recurring": True, "next_day": nxt, "days_until": (nxt - today) if nxt is not None else None,
            "window": {"before": before, "after": after}, "cut_rate": cut, "items": rows,
            "assumptions": ["the pattern is measured from past occurrences at your house; a new pattern can form once "
                            "players expect it", "offsets are whole days (UTC); the fishing tournament itself is "
                            "2 pm-4 pm realm time on the day", f"the {cut:.0%} AH cut; deposits excluded",
                            "needs at least 2 past occurrences with prices: early on, most items show 'not enough cycles'"]}

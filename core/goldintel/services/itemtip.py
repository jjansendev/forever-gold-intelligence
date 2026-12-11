"""The dashboard's item tooltip (GET /api/item-tip/<key>): one item's card, from data the app already has.

What WoW's own tooltip shows (name, quality, item level, slot / type / subtype, stats when the gear
catalogue or the game reported them, stack size, vendor price) plus Gold Intel's lines: what it sells for
(the shared sell quote, with its trust fields), the 30-day median, the 7 / 30-day trend, sales per day,
what it disenchants into (each material's chance, quantity and value after the cut, the expected total and
whether your own disenchant rates or typical ones are used; or that it can't be disenchanted), the cheapest material cost of a recipe that makes
it, and what your characters hold.

Light by design: it is fetched on hover. It reads the minute-cached item analysis (market/analysis.py), one
quote, a few small queries; never a whole page's computation. Answers are kept for TTL_S per (market, key,
data token), so moving the mouse back and forth costs nothing.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict

from ..market.analysis import analyse_item, data_token
from ..market.quote import TrustModel
from ..models import split_item_key

log = logging.getLogger("goldintel.itemtip")

TTL_S = 120
MAX_KEPT = 500
_kept: "OrderedDict[tuple, tuple[float, dict]]" = OrderedDict()
_lock = threading.Lock()

QUALITY = {0: "Poor", 1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic", 5: "Legendary", 6: "Artifact"}
CLASS = {0: "Consumable", 1: "Container", 2: "Weapon", 3: "Gem", 4: "Armor", 5: "Reagent", 6: "Projectile",
         7: "Trade Goods", 9: "Recipe", 11: "Quiver", 12: "Quest", 13: "Key", 15: "Miscellaneous"}
# InventoryType -> the slot WoW's tooltip names
SLOT = {1: "Head", 2: "Neck", 3: "Shoulder", 4: "Shirt", 5: "Chest", 6: "Waist", 7: "Legs", 8: "Feet", 9: "Wrist",
        10: "Hands", 11: "Finger", 12: "Trinket", 13: "One-Hand", 14: "Off Hand", 15: "Ranged", 16: "Back",
        17: "Two-Hand", 18: "Bag", 19: "Tabard", 20: "Chest", 21: "Main Hand", 22: "Off Hand", 23: "Held In Off-hand",
        24: "Ammo", 25: "Thrown", 26: "Ranged", 27: "Quiver", 28: "Relic"}
DE_CLASSES, DE_QUALITIES = (2, 4), (2, 3, 4)


def _forget_all() -> None:
    with _lock:
        _kept.clear()


def _stats(repo, iid: int, variant: str | None, item_key: str) -> dict:
    """{slot, armor, dps, stats: [[label, value]], basis} from the game's reading of this exact variant, else
    the gear catalogue (Forever's client data); {} for an item neither knows."""
    from ..gear import itemstats, rules, upgrades
    cat = upgrades.catalog_rows(repo, [iid]).get(iid)
    vkey = itemstats.key_from_item_key(item_key)
    game = itemstats.rows_for_items(repo, [iid]).get(vkey) if vkey else None
    if game:
        prof = itemstats.ingame_profile(game, cat)
    elif cat:
        prof = upgrades.profile(cat, variant=bool(variant))
    else:
        return {}
    inv = (game or {}).get("inv_type") or (cat or {}).get("inv_type")
    st = dict(prof.get("stats") or {})
    armor = st.pop("armor", None)
    lines = [[rules.STAT_LABEL.get(k, k), round(v, 2) if isinstance(v, float) else v]
             for k, v in sorted(st.items()) if isinstance(v, (int, float)) and not isinstance(v, bool) and v]
    out: dict = {"slot": SLOT.get(inv) if inv else None, "stats": lines, "basis": prof.get("basis"),
                 "vary": bool(prof.get("vary"))}
    if armor:
        out["armor"] = int(armor)
    if prof.get("dps"):
        out["dps"] = prof["dps"]
    return out


def _subtype(cls, sub) -> str | None:
    from ..gear import rules
    if cls == rules.WEAPON:
        return rules.WEAPON_TYPES.get(sub)
    if cls == rules.ARMOR:
        return rules.ARMOR_TYPES.get(sub)
    return None


def _craft_cost(svc, market_id: str, iid: int) -> dict | None:
    """The cheapest material cost per item made of a recipe (yours, then the shared recipe database) that
    makes this item: reagents bought at their buy quote (or a vendor). None when no recipe makes it or a
    material has no price."""
    repo = svc.repo
    recipes: list[tuple[str, dict, float]] = []
    for r in repo.query("""SELECT o.recipe_id, r.name, o.qty_min, o.qty_max, o.qty_expected FROM recipe_output o
                           JOIN recipe r ON r.recipe_id=o.recipe_id WHERE o.item_id=? LIMIT 8""", (iid,)):
        reag = {x["item_id"]: x["quantity"] for x in repo.query(
            "SELECT item_id, quantity FROM recipe_reagent WHERE recipe_id=?", (r["recipe_id"],))}
        made = r["qty_expected"] or (r["qty_min"] + r["qty_max"]) / 2
        recipes.append((r["name"], reag, made))
    if not recipes:
        try:
            for r in repo.query("SELECT name, reagents, makes_qty FROM recipe_catalog WHERE makes_item=? LIMIT 8", (iid,)):
                d = json.loads(r["reagents"]) if r["reagents"] else {}
                reag = {int(k): int(v) for k, v in (d.items() if isinstance(d, dict) else
                                                    ((x[0], x[1]) for x in d if isinstance(x, (list, tuple)) and len(x) >= 2))}
                recipes.append((r["name"], reag, r["makes_qty"] or 1))
        except Exception as e:  # noqa: BLE001 - an older database or a format this doesn't know: no craft line
            log.debug("item tip: recipe catalogue for %s: %s", iid, e)
    if not recipes:
        return None
    vendor = repo.vendor_buy_prices()
    tm = TrustModel(repo, svc.h, market_id, svc.clock())
    best: tuple[float, str] | None = None
    for name, reag, made in recipes:
        if not reag or not made:
            continue
        total, ok = 0.0, True
        for mid, q in reag.items():
            v = vendor.get(mid)                   # (price, source, observed_at) or None
            v = v[0] if isinstance(v, (tuple, list)) else v
            b = tm.buy_price(str(mid)).value
            unit = min(x for x in (v, b) if x is not None) if (v is not None or b is not None) else None
            if unit is None:
                ok = False
                break
            total += unit * q
        if ok and (best is None or total / made < best[0]):
            best = (total / made, name)
    return {"cost": round(best[0]), "recipe": best[1]} if best else None


def item_tip(svc, market_id: str, item_key: str) -> dict:
    now = svc.clock()
    repo = svc.repo
    memo = (market_id, item_key, data_token(repo), now // 60_000)
    with _lock:
        hit = _kept.get(memo)
        if hit and time.monotonic() - hit[0] < TTL_S:
            _kept.move_to_end(memo)
            return hit[1]
    iid, variant = split_item_key(item_key)
    meta = svc.item_meta(iid)
    name = meta.get("name") or svc.names([item_key]).get(item_key)
    a = analyse_item(repo, svc.h, market_id, item_key, now, name)
    sq = TrustModel(repo, svc.h, market_id, now).sell_price(item_key)
    q = meta.get("quality")
    cls = meta.get("class_id")
    out: dict = {
        "key": item_key, "item_id": iid, "variant": variant, "name": name, "quality": q,
        "quality_name": QUALITY.get(q) if q is not None else None,
        "item_level": meta.get("item_level"), "required_level": meta.get("required_level"),
        "type": CLASS.get(cls) if cls is not None else None, "subtype": _subtype(cls, meta.get("subclass_id")), "slot": None,
        "binding": None,                       # the app has no binding data (the game's tooltip shows it)
        "stack": meta.get("stackable"), "vendor_sell": meta.get("vendor_sell"),
        "market_id": market_id,
        "resale": sq.value, "resale_quote": {"conf": sq.confidence, "age": sq.age_s, "basis": sq.basis,
                                             "flags": list(sq.flags), "value": sq.value},
        "median": a.hist_median_30d, "trend_7d": a.trends.get("7d"), "trend_30d": a.trends.get("30d"),
        "sales_per_day": (a.demand or {}).get("units_per_day"), "sales_label": (a.demand or {}).get("label"),
        "days_of_history": a.days_of_history, "observed_at": a.observed_at,
    }
    from ..market.demand import add_credits, external_keys
    xs = external_keys(a.demand)        # the Sales / day line is TSM's (or blended with it): marker and credit
    if xs:
        out.update(xs)
        add_credits(out, [xs])
    try:
        out.update({k: v for k, v in _stats(repo, iid, variant, item_key).items() if v is not None})
    except Exception as e:  # noqa: BLE001 - stats are extra: never a failed tooltip
        log.warning("item tip: stats of %s: %s", item_key, e)
    # disenchanting: only weapons and armour of green quality and up can be (market/disenchant.py)
    from ..market.disenchant import disenchantable_kind
    if cls is not None and q is not None and (cls not in DE_CLASSES or q not in DE_QUALITIES):
        out["disenchant"] = {"can": False}
    elif cls is not None and not disenchantable_kind(cls, meta.get("subclass_id")):
        out["disenchant"] = {"can": False, "why": "wands can't be disenchanted"}
    else:
        # "Disenchants into": the one outcome (disenchanting/outcome.py) with the rates used, labelled
        de = svc.disenchant_value(market_id, iid)
        out["disenchant"] = {"can": True, "value": de.get("value"), "net": de.get("net"), "band": de.get("band"),
                             "rates": de.get("rates"), "priced_share": de.get("priced_share"), "trust": de.get("trust"),
                             "materials": [{k: m.get(k) for k in ("item_id", "name", "chance", "lo", "hi", "per", "when",
                                                                  "unit", "net_unit", "net_value", "conf", "age", "basis",
                                                                  "flags")} for m in de.get("materials") or []]} \
            if de else ({"can": True, "value": None, "why": svc.disenchant_none_reason(iid) or "no price for its materials"}
                        if cls is not None else None)
    try:
        out["craft"] = _craft_cost(svc, market_id, iid)
    except Exception as e:  # noqa: BLE001 - the craft line is extra too
        log.warning("item tip: craft cost of %s: %s", item_key, e)
        out["craft"] = None
    # what your characters hold: the newest snapshot of each place (bags, bank, mail, auctions), as the item page
    rows = repo.query("""SELECT s.character_id, s.quantity FROM inventory_snapshot s
                         JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                               GROUP BY character_id, location) m
                           ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                         WHERE s.item_id=?""", (iid,))
    here = svc.characters_at(market_id) if rows else set()
    out["held"] = {"units": sum(int(r["quantity"] or 0) for r in rows),
                   "here": sum(int(r["quantity"] or 0) for r in rows if int(r["character_id"]) in here)}
    with _lock:
        _kept[memo] = (time.monotonic(), out)
        while len(_kept) > MAX_KEPT:
            _kept.popitem(last=False)
    return out

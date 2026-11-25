"""Posting rules: how the addon prices what you sell (Sell tab, Post next, Cancel next).

A rule sets, as a percentage of the item's usual price (its 30-day median at that house, else its
market value) or as a fixed copper amount:
  min     never post below this (default 70% of usual). If the cheapest listing is under it you HOLD
          (or post at min, if `below` is "min").
  normal  the price when nobody else lists the item (default 100% of usual).
  max     never post above this (default 300%); a cheapest listing higher than max posts at max.
  mode    "match": the cheapest listing's price (on Forever the newest listing at a price sells
          first); "undercut": 1 copper under it.
  keep    leave this many in your bags; cap: post at most this many per item (0 = all).
  dur     1 = 12 h, 2 = 24 h, 3 = 48 h.
Floors always apply: a vendor's price + 1c, and (if craft_floor) the item's crafting cost.

Rules layer: item rule > item-class rule > default. Only the fields set at a layer override.
"""
from __future__ import annotations

DEFAULT = {"min": 70, "normal": 100, "max": 300, "mode": "match", "below": "hold", "keep": 0, "cap": 0, "dur": 2,
           "craft_floor": True}
PCT_FIELDS = ("min", "normal", "max")
COPPER_FIELDS = ("min_c", "normal_c", "max_c")
CLASSES = {0: "Consumables", 2: "Weapons", 4: "Armour", 5: "Reagents", 7: "Trade goods", 9: "Recipes",
           3: "Gems", 15: "Miscellaneous"}
SETTING = "post.rules"


def _clean(r: dict, partial: bool) -> dict:
    out: dict = {}
    for k in PCT_FIELDS:
        if r.get(k) not in (None, ""):
            v = float(r[k])
            if not 1 <= v <= 10000:
                raise ValueError(f"{k} must be 1-10000 (% of the usual price)")
            out[k] = v
    for k in COPPER_FIELDS:
        if r.get(k) not in (None, ""):
            v = int(r[k])
            if v <= 0:
                raise ValueError(f"{k} must be a positive copper amount")
            out[k] = v
    if r.get("mode") not in (None, ""):
        if r["mode"] not in ("match", "undercut"):
            raise ValueError("mode must be match or undercut")
        out["mode"] = r["mode"]
    if r.get("below") not in (None, ""):
        if r["below"] not in ("hold", "min"):
            raise ValueError("below must be hold or min")
        out["below"] = r["below"]
    for k, lo, hi in (("keep", 0, 100000), ("cap", 0, 100000), ("dur", 1, 3)):
        if r.get(k) not in (None, ""):
            v = int(r[k])
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be {lo}-{hi}")
            out[k] = v
    if r.get("craft_floor") is not None:
        out["craft_floor"] = bool(r["craft_floor"])
    if r.get("hold") is not None:
        out["hold"] = bool(r["hold"])            # never post this item / class
    if not partial:
        out = {**DEFAULT, **out}
    if out.get("min") and out.get("max") and out["min"] > out["max"]:
        raise ValueError("min can't be above max")
    if out.get("min_c") and out.get("max_c") and out["min_c"] > out["max_c"]:
        raise ValueError("min can't be above max")
    return out


def validate(rules: dict) -> dict:
    rules = rules or {}
    return {"default": _clean(rules.get("default") or {}, partial=False),
            "classes": {str(int(k)): _clean(v, True) for k, v in (rules.get("classes") or {}).items() if v},
            "items": {str(int(k)): _clean(v, True) for k, v in (rules.get("items") or {}).items() if v}}


def load(repo) -> dict:
    try:
        return validate(repo.get_setting(SETTING) or {})
    except (ValueError, TypeError):
        return validate({})


def for_addon(rules: dict) -> dict:
    """Compact form for GoldIntelData.lua (numeric keys for classes and items)."""
    return {"d": rules["default"], "c": {int(k): v for k, v in rules["classes"].items()},
            "i": {int(k): v for k, v in rules["items"].items()}}


def resolve(rules: dict, item_id: int, class_id: int | None) -> dict:
    r = dict(rules["default"])
    if class_id is not None:
        r.update(rules["classes"].get(str(class_id), {}))
    r.update(rules["items"].get(str(item_id), {}))
    return r


def price(rule: dict, usual: int | None, lowest: int | None, vendor: int = 0, craft: int | None = None) -> dict:
    """The same decision the addon makes, for previews in the app. {'action': post|hold, 'price', 'why'}."""
    def amt(pct_key, c_key):
        if rule.get(c_key):
            return int(rule[c_key])
        return int(usual * rule[pct_key] / 100) if usual else None
    if rule.get("hold"):
        return {"action": "hold", "price": None, "why": "rule says never post"}
    lo, normal, hi = amt("min", "min_c"), amt("normal", "normal_c"), amt("max", "max_c")
    floor = max(vendor + 1, (craft or 0) if rule.get("craft_floor") else 0, lo or 0)
    if lowest is None:
        if normal is None:
            return {"action": "hold", "price": None, "why": "no price to go on"}
        return {"action": "post", "price": max(floor, step_down(normal, 0)), "why": "nobody else lists it: normal price"}
    target = lowest if rule["mode"] == "match" else lowest - step(lowest)
    if hi and target > hi:
        return {"action": "post", "price": step_down(hi, 0), "why": "cheapest listing is above max: max price"}
    if target < floor:
        if rule.get("below") == "min" and lo:
            return {"action": "post", "price": max(floor, lo), "why": "cheapest listing is under min: min price"}
        return {"action": "hold", "price": None, "why": "cheapest listing is under your min: hold"}
    return {"action": "post", "price": target, "why": "matches the cheapest listing" if rule["mode"] == "match"
            else "one step under the cheapest listing"}


def step(p: int) -> int:
    return 1                       # undercut by 1 copper


def step_down(p: int, _unused: int = 0) -> int:
    return max(1, int(p))


# ── sniper settings (the addon's Snipe tab) ──────────────────────────────────
SNIPER_SETTING = "sniper.settings"
SNIPER_DEFAULT = {"pct": 40, "roi": 20, "min_profit": 2000, "sound": True, "vendor": True, "flip": True, "resale": True}


def sniper_validate(d: dict, now: int) -> dict:
    out = dict(SNIPER_DEFAULT)
    for k, lo, hi in (("pct", 5, 95), ("roi", 1, 500), ("min_profit", 1, 10_000_000)):
        if d.get(k) not in (None, ""):
            v = int(float(d[k]))
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be {lo}-{hi}")
            out[k] = v
    for k in ("sound", "vendor", "flip", "resale"):
        if d.get(k) is not None:
            out[k] = bool(d[k])
    if not (out["vendor"] or out["flip"] or out["resale"]):
        raise ValueError("turn on at least one kind of snipe")
    out["t"] = now // 1000                       # the addon applies settings newer than what it last applied
    return out


def sniper_load(repo) -> dict:
    return repo.get_setting(SNIPER_SETTING) or dict(SNIPER_DEFAULT)

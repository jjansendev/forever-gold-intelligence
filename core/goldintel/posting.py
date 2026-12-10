"""Posting rules: how the addon prices what you sell (Sell tab, Post next, Cancel next).

A rule sets, as a percentage of the item's usual price or as a fixed copper amount:
  usual   what "usual price" means: "median" (default: its 30-day median at that house, else its
          market value) or "resale" (the app's sell quote, market/quote.py: what it would really sell
          for now, lower in a falling market; the median when the data file has no quote for it)
  min     never post below this (default 70% of usual). If the cheapest listing is under it you HOLD
          (or post at min, if `below` is "min").
  normal  the price when nobody else lists the item (default 100% of usual).
  max     never post above this (default 300%); a cheapest listing higher than max posts at max.
  mode    "match": the cheapest listing's price (on Forever the newest listing at a price sells
          first); "undercut": 1 copper under it.
  keep    leave this many in your bags; cap: post at most this many per item (0 = all).
  dur     the client's duration code 1/2/3 (hours: market/durations.py, assumed 2/8/24 h until seen in game).
Floors always apply: a vendor's price + 1c, and (if craft_floor) the item's crafting cost.
Posting v2 (TSM-style deposit protection):
  max_expires  stop reposting an item after this many expiries in a row (no sale in between); 0 = off.
  ignore_short ignore other sellers' auctions with SHORT time left (under 30 min) when picking the
               price to match or undercut: they're about to expire.
  cost_floor   never post below your cost basis (what you paid in the Flip Tracker, or the material
               cost in the Craft Tracker) after the AH cut, plus the deposit you can expect to lose:
               deposit x P(the listing expires) (decision 6, GB-057). A deposit refunded with the sale is
               not a cost. Turn it off for an item (or by type) to override.

Rules layer: item rule > item-class rule > default. Only the fields set at a layer override.
"""
from __future__ import annotations

import math
import logging
log = logging.getLogger("goldintel.posting")

DEFAULT = {"min": 70, "normal": 100, "max": 300, "mode": "match", "below": "hold", "keep": 0, "cap": 0, "dur": 2,
           "craft_floor": True, "max_expires": 3, "ignore_short": True, "cost_floor": True, "usual": "median"}
USUAL = ("median", "resale")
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
    if r.get("usual") not in (None, ""):
        if r["usual"] not in USUAL:
            raise ValueError("usual must be median or resale")
        out["usual"] = r["usual"]
    if r.get("below") not in (None, ""):
        if r["below"] not in ("hold", "min"):
            raise ValueError("below must be hold or min")
        out["below"] = r["below"]
    for k, lo, hi in (("keep", 0, 100000), ("cap", 0, 100000), ("dur", 1, 3), ("max_expires", 0, 100)):
        if r.get(k) not in (None, ""):
            v = int(r[k])
            if not lo <= v <= hi:
                raise ValueError(f"{k} must be {lo}-{hi}")
            out[k] = v
    for k in ("craft_floor", "ignore_short", "cost_floor"):
        if r.get(k) is not None:
            out[k] = bool(r[k])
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


def for_addon(rules: dict, saved: bool = False) -> dict:
    """Compact form for GoldIntelData.lua (numeric keys for classes and items). `set`: you saved rules in the app;
    until then the game's own "1c under the cheapest" option applies over the default rule (TAB-GAMEA-003)."""
    out = {"d": rules["default"], "c": {int(k): v for k, v in rules["classes"].items()},
           "i": {int(k): v for k, v in rules["items"].items()}}
    if saved:
        out["set"] = True
    return out


def resolve(rules: dict, item_id: int, class_id: int | None) -> dict:
    r = dict(rules["default"])
    if class_id is not None:
        r.update(rules["classes"].get(str(class_id), {}))
    r.update(rules["items"].get(str(item_id), {}))
    return r


def cost_floor(cost: float | None, cut_rate: float, deposit: float | None = None) -> int | None:
    """The lowest unit price that gets your cost back after the AH cut, plus the EXPECTED unrefunded deposit
    per unit (`deposit` = deposit x P(expire), decision 6): ceil(cost / (1 - cut) + deposit). The deposit is not
    grossed up by the cut (the AH doesn't take a cut of it) and a refunded deposit costs nothing (GB-057).
    Inputs are unrounded per-unit amounts (GB-058). Same formula as the addon's ns.costFloor (Selling.lua).
    deposit None = unknown: the floor leaves it out (a labelled default, GF-13); price() then marks its result
    `deposit_known` False with the floor's basis."""
    if not cost or cost <= 0:
        return None
    if not 0 <= cut_rate < 1:
        raise ValueError("cut_rate must be in [0, 1)")
    return math.ceil(cost / (1 - cut_rate) + (deposit or 0))


def lowest_competitor(listings, rule: dict) -> int | None:
    """listings: (unit price, time_left_band) of OTHER sellers' auctions; band 0 = SHORT (< 30 min).
    With ignore_short, auctions about to expire don't set the price."""
    keep = [u for u, band in listings if not (rule.get("ignore_short") and band == 0)]
    return min(keep) if keep else None


def usual_price(rule: dict, median: int | None, market_value: int | None = None, resale: int | None = None) -> int | None:
    """The price a rule's percentages are of: the sell quote when the rule says "resale" and there is
    one, else the median, else the market value (as the addon's Selling.lua does)."""
    if rule.get("usual") == "resale" and resale:
        return resale
    return median or market_value or None


def price(rule: dict, usual: int | None, lowest: int | None, vendor: int = 0, craft: int | None = None, *,
          cost_basis: float | None = None, cut_rate: float | None = None, deposit: float | None = None,
          expires: int = 0) -> dict:
    """The same decision the addon makes, for previews in the app. {'action': post|hold, 'price', 'why'}.
    cost_basis/deposit: per unit; expires: expiries in a row since your last sale of the item."""
    def amt(pct_key, c_key):
        if rule.get(c_key):
            return int(rule[c_key])
        return int(usual * rule[pct_key] / 100) if usual else None
    if rule.get("hold"):
        return {"action": "hold", "price": None, "why": "rule says never post"}
    if rule.get("max_expires") and expires >= rule["max_expires"]:
        return {"action": "hold", "price": None,
                "why": f"expired {expires} times in a row: not reposting (rule: stop after {rule['max_expires']})"}
    lo, normal, hi = amt("min", "min_c"), amt("normal", "normal_c"), amt("max", "max_c")
    if cut_rate is None:                         # house unknown: the conservative default (fees.py)
        from .fees import DEFAULT_CUT
        cut_rate = DEFAULT_CUT
    cf = cost_floor(cost_basis, cut_rate, deposit) if rule.get("cost_floor") else None
    out = _price(rule, usual, lowest, vendor, craft, lo, normal, hi, cf)
    if cf is not None and deposit is None:
        # the floor is cost / (1 - cut) without the deposit: the expected unrefunded deposit is unknown (GF-13)
        out["deposit_known"] = False
        out["floor_basis"] = "cost after the AH cut; the expected deposit loss is unknown and not included"
    return out


def _price(rule: dict, usual: int | None, lowest: int | None, vendor: int, craft: int | None, lo: int | None,
           normal: int | None, hi: int | None, cf: int | None) -> dict:
    floor = max(vendor + 1, (craft or 0) if rule.get("craft_floor") else 0, lo or 0, cf or 0)
    if lowest is None:
        if normal is None:
            return {"action": "hold", "price": None, "why": "no price to go on"}
        return {"action": "post", "price": max(floor, step_down(normal, 0)), "why": "nobody else lists it: normal price"}
    target = lowest if rule["mode"] == "match" else lowest - step(lowest)
    if hi and target > hi:
        return {"action": "post", "price": max(floor, step_down(hi, 0)), "why": "cheapest listing is above max: max price"}
    if target < floor:
        if cf and cf >= floor:
            return {"action": "hold", "price": None, "floor": cf,
                    "why": f"cheapest listing is under your cost + fees ({cf}c): hold (turn off the cost floor to override)"}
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


# ── posting v2 inputs for the addon: cost basis and expiries in a row ────────
EXPIRE_WINDOW_DAYS = 14          # older expiries don't count towards max_expires


def expire_streaks(repo, now: int) -> dict[int, int]:
    """Per item: expiries since your last sale of it (all characters, last EXPIRE_WINDOW_DAYS days)."""
    out: dict[int, int] = {}
    for r in repo.query("SELECT item_id, kind FROM auction_mail WHERE kind IN ('sale','expired') AND item_id IS NOT NULL "
                        "AND occurred_at>=? ORDER BY occurred_at, mail_id", (now - EXPIRE_WINDOW_DAYS * 86_400_000,)):
        out[r["item_id"]] = out.get(r["item_id"], 0) + 1 if r["kind"] == "expired" else 0
    return {k: v for k, v in out.items() if v > 0}


def cost_basis(svc) -> dict[int, dict]:
    """Per item you still hold from a flip or a craft: {'cost': unit cost, 'source': flip|craft,
    'deposit': the expected unrefunded deposit per unit (deposit paid x P(expire), decision 6) or None,
    'deposit_paid', 'p_expire'}. The higher of the two costs when both apply."""
    from .flipping.scorecard import deposit_losses
    from .flipping.tracker import match
    repo = svc.repo
    out: dict[int, dict] = {}
    rows = repo.query(
        "SELECT kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, deposit, net FROM auction_mail "
        "WHERE kind IN ('purchase','sale') AND item_id IS NOT NULL AND market_id IS NOT NULL ORDER BY occurred_at, mail_id")
    try:
        rows += [{"kind": "removal", "occurred_at": x["created_at"], "market_id": None, "item_id": x["item_id"],
                  "item_name": None, "quantity": x["quantity"], "value": x["value"]}
                 for x in repo.query("SELECT * FROM tracker_removal WHERE tracker='flip'")]
        rows.sort(key=lambda r: (r["occurred_at"], r["kind"] == "removal"))
    except Exception as exc:  # noqa: BLE001 - older database without removals
        log.warning("posting: tracker removals unreadable: %s", exc)
    _, open_lots = match(rows)
    for iid, lots in open_lots.items():
        q = sum(l["qty"] for l in lots)
        if q > 0:
            out[iid] = {"cost": sum(l["unit"] * l["qty"] for l in lots) / q, "source": "flip"}
    if repo.one("SELECT 1 x FROM craft_log LIMIT 1"):
        try:
            from .crafting.tracker import track
            for s in track(svc, 90).get("open", []):
                if s.get("avg_cost") and s["avg_cost"] > out.get(s["item_id"], {}).get("cost", 0):
                    out[s["item_id"]] = {"cost": s["avg_cost"], "source": "craft"}
        except Exception as exc:  # noqa: BLE001 - no recipe database: no craft cost basis
            log.warning("posting: no craft cost basis: %s", exc)
    deps = deposit_losses(repo)
    for iid, v in out.items():
        d = deps.get(str(iid))
        v["deposit"] = d["loss"] if d else None
        v["deposit_paid"] = d["deposit"] if d else None
        v["p_expire"] = round(d["p_expire"], 4) if d else None
    return out


def _num(x: float) -> str:
    """A per-unit amount for the data file without rounding it to whole copper (GB-058): up to 4 decimals."""
    s = f"{float(x):.4f}".rstrip("0").rstrip(".")
    return s or "0"


def for_addon_v2(svc, now: int) -> dict:
    """{'cb': {item: 'cost,deposit,src'}, 'xs': {item: expiries in a row}} for GoldIntelData.lua.
    cost and deposit (the expected unrefunded deposit) are per unit and NOT rounded up to whole copper (GB-058):
    the addon computes the same floor as the app (ceil once, at the end)."""
    cb = {int(i): f"{_num(v['cost'])},{_num(v['deposit'] or 0)},{v['source'][0]}"
          for i, v in cost_basis(svc).items()}
    return {"cb": cb, "xs": {int(k): int(v) for k, v in expire_streaks(svc.repo, now).items()}}

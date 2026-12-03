"""Item intel in game (P5-02): the dashboard's item page, compact, for the items that matter.

GoldIntelData.ext.intel = {v = 1, t, tz = "UTC+01:00", houses = {kind = {rows = {...}, total = N?}}}.
One row per item and house, built from the same service calls as the dashboard's item page
(`Services.item_detail`, /api/items/<key>) and its hour-of-day card (/api/items/<key>/hours), so the
same `id` (the item key) shows the same numbers in both UIs:

  id    item key (the dashboard's #/item/<id>)       item, n   item id, name
  w     why it is exported: c cart, w watchlist, a your auctions, i your bags/bank, d top deal, u gear upgrade
  s     the sell quote (Services.sell_quote: what a sale is likely to fetch, before the cut), with its
        trust fields cf / fl / ag / vd (companion/trustexport.row_fields)
  b, bc the buy quote and its confidence %
  mv, mn  the current market value and cheapest listing (only while the newest scan is current)
  md, av, dh  the N-day median and average (analysis.hist_median_30d / hist_avg_30d) and N
  t7, t30, vo trends (fraction per period, analysis.trends) and 30-day volatility
  lo, hi  lowest and highest daily market value in the last 30 days (the item page's price chart)
  d, dl, dq   demand: units/day, lo80, trust letter g/r/p (analysis.demand)
  hr    hour of day (market/hours.item_profile + the route's trust): {b = buy hour, br = rel, s = sell hour,
        sr = rel, cf = %, n = days}; without a reliable pattern {n = days} only; no hourly data: absent;
        false: not computed (only the first HOURS_LIMIT rows of a house get it: ~0.1 s an item)
  vs    what a vendor pays; de, dn: disenchant value and after the cut (Services.disenchant_value);
        dx = 1: a kind Forever won't disenchant (wands, market/disenchant.disenchantable_kind);
        dm: what it disenchants into, 'mat:chance%:lo:hi:net;...' (net: expected copper per disenchant after the
        cut), dr: the rates used 'y<n>' yours / 'b<n>' blended / 't' typical (disenchanting/outcome.py)
  ys    your sales in 30 days {n = sold, a = avg each, st = sell-through, net} (Services.sales)
  q     units you hold (bags, bank, ...); up: gear upgrade {s = slot, g = gain, c = character} (gear/upgrades)

Crafted-from cost is not repeated here: the core file already carries every recipe's cost (the tab reads
it through D.craftFor, the same numbers as the tooltip). An item outside these lists isn't in the file;
the tab says so and points to the app.
"""
from __future__ import annotations

import logging
import re
import time

NAME = "intel"
VERSION = 1
LIMIT = 60                        # items per house
CANDIDATES = 240                  # items looked at per house before the cap (bags can hold hundreds)
BUDGET = 64 * 1024
HOURS_LIMIT = 30                  # rows per house that get the hour-of-day profile
UPGRADES = 5                      # the best gear upgrades per house that are exported as items
DEALS = 25

log = logging.getLogger("goldintel.ingame.intel")
_ID = re.compile(r"^[0-9]+$")
WHY_ORDER = "cwaudi"              # priority when the cap cuts: cart, watchlist, auctions, upgrades, deals, bags


def _tz() -> tuple[str | None, int]:
    """The computer's time zone (the game runs on it), as the dashboard does it with the browser's (GB-100): its
    IANA zone (daylight saving included) when it can be found, else this computer's own DST-aware local time;
    never one fixed offset for the whole 30-day window. Plus the offset now."""
    from ...market.hours import SYSTEM_LOCAL, system_zone_name
    return system_zone_name() or SYSTEM_LOCAL, int(time.localtime().tm_gmtoff // 60)


def _r(v, nd=3):
    return None if v is None else round(float(v), nd)


def _clean(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _candidates(ctx, kind: str, market_id: str, upgrades: dict) -> dict[str, set]:
    """item key -> why letters, for one house."""
    repo = ctx.svc.repo
    why: dict[str, set] = {}

    def add(key, letter):
        key = str(key)
        if _ID.match(key):
            why.setdefault(key, set()).add(letter)

    for c in ctx.data.get("cart") or []:
        if kind in (c.get("at"), c.get("to")):
            add(c.get("id"), "c")
    mk = (ctx.data.get("markets") or {}).get(kind) or {}
    for k in mk.get("watch") or []:
        add(k, "w")
    for r in repo.query("SELECT item_key FROM watchlist WHERE market_id=?", (market_id,)):
        add(r["item_key"], "w")
    try:
        for r in repo.query("SELECT DISTINCT item_id FROM own_auction WHERE market_id=?", (market_id,)):
            add(r["item_id"], "a")
    except Exception as e:  # noqa: BLE001 - an old database without the table
        log.debug("intel own auctions: %s", e)
    for d in (mk.get("deals") or [])[:DEALS]:
        add(d.get("id"), "d")
    for d in (mk.get("cross") or [])[:10]:
        add(d.get("id"), "d")
    for iid in list(upgrades)[:UPGRADES]:
        add(iid, "u")
    for iid in _held(repo, ctx.svc.characters_at(market_id)):      # your bags where you can sell (TAB-PAR-007)
        add(iid, "i")
    return why


def _held(repo, here: set[int] | None = None) -> dict[int, int]:
    """Units held per item: the newest snapshot of each character and location (as Services.item_detail).
    here: only these characters (the ones that can sell at the house, GB-176), as the Item page counts them."""
    out: dict[int, int] = {}
    try:
        # newest snapshot of each character and place, in one pass (GB-019: the correlated MAX per row was
        # quadratic in the number of snapshots: >10 s after ~30 logins)
        rows = repo.query("""SELECT s.character_id, s.item_id, s.quantity FROM inventory_snapshot s
                             JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                                   GROUP BY character_id, location) m
                               ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at""")
    except Exception as exc:  # noqa: BLE001
        log.warning("intel: inventory unreadable, held counts left out: %s", exc)
        return out
    for r in rows:
        if here is not None and int(r["character_id"]) not in here:
            continue
        out[int(r["item_id"])] = out.get(int(r["item_id"]), 0) + int(r["quantity"] or 0)
    return out


def _upgrades(svc, market_id: str) -> dict[int, dict]:
    """item id -> {s, g, c}: the app's 'Upgrades for you' rows at this house (best gain per item), best
    per gold first. The character whose home is this house, else the page's default character."""
    from ...gear.upgrades import upgrades
    chars = svc.repo.query("SELECT character_id, home_market_id FROM character ORDER BY name")
    cid = next((c["character_id"] for c in chars if c.get("home_market_id") == market_id), None)
    res = upgrades(svc, cid, market_id) or {}
    who = (res.get("character") or {}).get("name") or ""
    out: dict[int, dict] = {}
    for r in res.get("rows") or []:
        iid = int(r["item_id"])
        if iid not in out or (r.get("gain") or 0) > out[iid]["g"]:
            out[iid] = {"s": r.get("slot_name") or "", "g": _r(r.get("gain"), 1), "c": who}
    return out


def hours_for(svc, market_id: str, key: str, tz_name, tz_offset) -> dict:
    """The dashboard's /api/items/<key>/hours answer (market/hours.item_profile + the route's trust)."""
    from ...api.server import App
    from ...market.hours import item_profile
    out = item_profile(svc.repo, market_id, key, svc.clock(), tz_name=tz_name, tz_offset=tz_offset, days=30)
    return App._hours_trust(svc, market_id, out)      # the route's own trust rule (no instance state)


def _hours_row(h: dict) -> dict | None:
    if not h or not h.get("days"):
        return None
    best = h.get("best") or {}
    out = {"n": int(h["days"])}
    b, s = best.get("buy"), best.get("sell")
    if b and s:
        out.update(b=int(b["hour"]), br=_r(b["rel"]), s=int(s["hour"]), sr=_r(s["rel"]))
    t = h.get("trust") or {}
    if t.get("conf") is not None:
        out["cf"] = int(round(float(t["conf"]) * 100))
    return out


def rates_code(r: dict) -> str:
    """'y<n>' your rates (n disenchants), 'b<n>' blended with n of yours, 't' typical (as the data file's bands)."""
    return {"yours": "y", "blended": "b"}.get(r["source"], "t") + (str(r["n"]) if r["source"] != "typical" and r["n"] else "")


def de_mats(de: dict, top: int = 4) -> str:
    """The disenchant breakdown, compact: 'mat:chance%:lo:hi:net;...' (net = expected copper per disenchant after
    the cut; '' unknown), the most valuable / likely first (disenchanting/outcome.de_outcome)."""
    parts = []
    for m in (de.get("materials") or [])[:top]:
        c = m.get("chance")
        cs = "" if c is None else (f"{round(c * 100, 1):g}" if c < 0.1 else str(round(c * 100)))
        parts.append(f"{m['item_id']}:{cs}:{m.get('lo') or ''}:{m.get('hi') or ''}:{m.get('net_value') or ''}")
    return ";".join(parts)


def item_row(ctx, model, market_id: str, key: str, *, de_table, de_cache, sales, held, ups,
             name: str | None = None) -> dict | None:
    """One item's row (None: nothing to show). model: market/quote.TrustModel for the house."""
    from ...market.disenchant import DE_CLASSES, DE_QUALITIES, disenchantable_kind
    from ...market.history import epoch_day
    svc = ctx.svc
    iid = int(key)
    a = model.analysis(key)
    sq, bq = model.sell_price(key), model.buy_price(key)
    meta = svc.item_meta(iid)
    de = svc.disenchant_value(market_id, iid, de_table, de_cache)
    if sq.value is None and a.hist_median_30d is None and not de:
        return None
    today = epoch_day(svc.clock())
    hist = [r["market_value"] for r in svc.repo.price_daily(market_id, key, today - 29, today) if r.get("market_value")]  # the 30-day window
    dem = a.demand or {}
    row = {"id": key, "item": iid, "n": name or a.name or meta.get("name") or "",
           "s": sq.value, **ctx.trust(sq.fields()),
           "b": bq.value, "bc": int(round(bq.confidence * 100)) if bq.value is not None else None,
           "mv": a.market_value if a.live else None, "mn": a.current_min if a.live else None,
           "md": a.hist_median_30d, "av": a.hist_avg_30d, "dh": a.days_of_history,
           "t7": _r((a.trends or {}).get("7d")), "t30": _r((a.trends or {}).get("30d")), "vo": _r(a.volatility_30d),
           "lo": min(hist) if hist else None, "hi": max(hist) if hist else None,
           "d": _r(dem.get("units_per_day"), 1), "dl": _r(dem.get("lo80"), 1),
           "dq": {"good": "g", "rough": "r", "poor": "p"}.get(dem.get("label") or ""),
           "vs": meta.get("vendor_sell") or None,
           "de": de["value"] if de else None, "dn": de["net"] if de else None,
           "dm": de_mats(de) if de else None, "dr": rates_code(de["rates"]) if de else None,
           "dx": 1 if (meta.get("class_id") in DE_CLASSES and meta.get("quality") in DE_QUALITIES
                       and not disenchantable_kind(meta.get("class_id"), meta.get("subclass_id"))) else None,
           "q": held.get(iid) or None, "up": ups.get(iid)}
    ys = sales.get(iid)
    if ys and ys.get("sold"):
        row["ys"] = _clean({"n": int(ys["sold"]), "a": ys.get("avg_unit"), "st": ys.get("sell_through"),
                            "net": int(ys.get("net") or 0)})
    return _clean(row)


def build(ctx):
    from ...disenchanting.rates import rated_table_for
    from ...market.quote import TrustModel
    svc = ctx.svc
    if not any(ctx.houses.values()):
        return None                                   # no house in the file yet: no section
    tz = _tz()
    from ...market.hours import tz_from
    try:
        sales = {r["item_id"]: r for r in svc.sales(30)["items"] if r.get("item_id") is not None}
    except Exception as e:  # noqa: BLE001 - no mail data yet
        log.debug("intel sales: %s", e)
        sales = {}
    de_table = rated_table_for(svc.repo)          # your disenchant rates where you have them
    houses = {}
    for kind, market_id in sorted(ctx.houses.items()):
        if not market_id:
            continue
        try:
            ups = _upgrades(svc, market_id)
        except Exception as e:  # noqa: BLE001 - upgrades are extra; no gear data, unknown class...
            log.debug("intel upgrades %s: %s", market_id, e)
            ups = {}
        held = _held(svc.repo, svc.characters_at(market_id))      # per house, as the Item page (TAB-PAR-007)
        why = _candidates(ctx, kind, market_id, ups)
        order = sorted(why, key=lambda k: (min(WHY_ORDER.index(x) for x in why[k]), -held.get(int(k), 0), int(k)))
        model = TrustModel(svc.repo, svc.h, market_id, ctx.now)
        rows, de_cache = [], {}
        order = order[:CANDIDATES]
        names = svc.names(order)
        for key in order:
            r = item_row(ctx, model, market_id, key, de_table=de_table, de_cache=de_cache, sales=sales, held=held,
                         ups=ups, name=names.get(key))
            if r is None:
                continue
            r["w"] = "".join(x for x in WHY_ORDER if x in why[key])
            rows.append(r)
        # the cap keeps what you asked for first (cart, watchlist, auctions), then the most valuable of the rest
        rows.sort(key=lambda r: (min(WHY_ORDER.index(x) for x in r["w"]) if r["w"][0] in "cwa" else 3,
                                 -((r.get("s") or r.get("md") or 0) * max(1, r.get("q") or 1))))
        out = ctx.cap(rows, LIMIT)
        # the hour-of-day profile (~0.1 s an item: a permutation test per series) for the first rows only;
        # hr = false: not computed for this row (the tab sends you to the app's item page for it)
        for i, r in enumerate(out["rows"]):
            if i >= HOURS_LIMIT:
                r["hr"] = False
                continue
            try:
                h = _hours_row(hours_for(svc, market_id, r["id"], *tz))
            except Exception as e:  # noqa: BLE001 - the hours card never breaks the item page either
                log.debug("intel hours %s: %s", r["id"], e)
                h = None
            if h:
                r["hr"] = h
        houses[kind] = out
    from ...market.hours import slot_minute
    zone = tz_from(*tz)
    # tzm: minutes past the hour the hourly buckets start at in a :30/:45 zone (GB-198); left out when 0
    return {"houses": houses, "tz": zone[1], **({"tzm": m} if (m := slot_minute(zone[0], svc.clock())) else {})}

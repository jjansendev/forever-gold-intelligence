"""Inventory health: where your gold is stuck.

- Days of cover: what you hold of an item (bags, bank, mail, your auctions; every character, latest
  record per place; only characters that can sell at the house, as My Items) divided by the house's
  sizing demand (units sold a day, the LOW end of the 80% range, market/demand.py). "At your share"
  divides by your share of those sales (measured where you have sales; else assumed from the number
  of listings of the item at the house, 25% at most: market/demand.share), as the rest of the app does. Over 30 days at your share = overstocked.
- Aged stock: open positions of the Flip Tracker (bought on the AH, not sold) and the Craft Tracker
  (crafted, not sold), with how long you've held them. Over 14 days = aged.
- Return per strategy: realised results from the trackers over the window: same-house flips
  (resale), cross-AH flips, crafts sold, and units you vendored or disenchanted (what you got back,
  as you entered it, minus what they cost you).
Values use the latest daily market value of the house (date shown) or the vendor price; items with
neither are counted but not valued. Nothing is estimated where the data is missing.
"""
from __future__ import annotations

from .market.demand import SHARE_FLOOR, add_credits, estimate_market, external_keys, share, share_label, sizing
from .market.history import epoch_day

DAY_MS = 86_400_000
SHARE = 0.25            # the default share of a house's sales (market/demand.DEFAULT_SHARE) when yours isn't measured
#                         and the item's listing count is unknown; with a known count the default is lowered
#                         (demand.assumed_share: 1 / (listings + 1), never under SHARE_FLOOR)
OVERSTOCK_DAYS = 30
AGED_DAYS = 14


def _stock(repo, here: set[int] | None = None) -> dict[int, dict]:
    """What you hold; `here`: only these characters (the ones that can sell at the house, as My Items)."""
    out: dict[int, dict] = {}
    for r in repo.query(
            """SELECT s.character_id, s.item_id, s.location, s.quantity, s.observed_at FROM inventory_snapshot s
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                     GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at"""):
        if here is not None and int(r["character_id"]) not in here:
            continue
        e = out.setdefault(r["item_id"], {"qty": 0, "on_ah": 0, "observed_at": 0})
        e["qty"] += r["quantity"]
        e["observed_at"] = max(e["observed_at"], r["observed_at"])
        if r["location"] == "auctions":
            e["on_ah"] += r["quantity"]
    return out


def _prices(repo, market_id: str | None, ids: list[int], today: int) -> dict[int, dict]:
    """Latest daily market value per item (last 30 days) of the house."""
    out: dict[int, dict] = {}
    if not market_id or not ids:
        return out
    for i in range(0, len(ids), 500):
        chunk = [str(x) for x in ids[i:i + 500]]
        for r in repo.query(
                f"""SELECT p.item_key, p.day, p.market_value FROM price_daily p
                    JOIN (SELECT item_key, MAX(day) d FROM price_daily WHERE market_id=? AND day>=?
                          AND market_value IS NOT NULL AND item_key IN ({','.join('?' * len(chunk))}) GROUP BY item_key) m
                      ON m.item_key=p.item_key AND m.d=p.day
                    WHERE p.market_id=?""", (market_id, today - 30, *chunk, market_id)):
            out[int(r["item_key"])] = {"value": r["market_value"], "day": r["day"]}
    return out


def _strategy(name: str, label: str, rows: list[dict], *, days_key: str | None = None) -> dict:
    known = [r for r in rows if r.get("cost") is not None and r.get("profit") is not None]
    cost = sum(r["cost"] for r in known)
    profit = sum(r["profit"] for r in known)
    out = {"strategy": name, "label": label, "trades": len(rows), "units": sum(r.get("qty") or 0 for r in rows),
           "cost": cost, "proceeds": sum(r.get("proceeds") or 0 for r in known), "profit": profit,
           "roi": round(profit / cost, 4) if cost else None, "unknown_cost": len(rows) - len(known),
           "wins": sum(1 for r in known if r["profit"] > 0), "avg_days_held": None, "roi_per_day": None}
    if days_key:
        held = [r for r in known if r.get(days_key) is not None]
        units = sum(r.get("qty") or 0 for r in held)
        if units:
            out["avg_days_held"] = round(sum(r[days_key] * (r.get("qty") or 0) for r in held) / units, 1)
            # return per day your gold was tied up (profit / gold-days): compares fast and slow strategies
            gold_days = sum(r["cost"] * max(r[days_key], 0.1) for r in held)
            out["roi_per_day"] = round(sum(r["profit"] for r in held) / gold_days, 5) if gold_days else None
    return out


def inventory_health(svc, market_id: str | None, days: int = 90) -> dict:
    from .crafting.tracker import track as craft_track
    from .flipping.tracker import track as flip_track
    repo, now = svc.repo, svc.clock()
    today = epoch_day(now)
    # only characters that can sell at this house, as My Items (GB-176); an Alliance alt's herbs aren't
    # stock at the Horde house (TAB-APPB-015)
    stock = _stock(repo, svc.characters_at(market_id) if market_id else None)
    ids = sorted(stock)
    info = repo.items(ids) if ids else {}
    prices = _prices(repo, market_id, ids, today)
    demand = estimate_market(repo, market_id, now, keys={str(i) for i in ids}) if market_id and ids else {}

    items, unvalued = [], 0
    for iid in ids:
        s, it = stock[iid], info.get(iid) or {}
        p = prices.get(iid)
        unit, basis = (p["value"], "AH") if p else ((it.get("vendor_sell"), "vendor") if it.get("vendor_sell") else (None, None))
        if unit is None:
            unvalued += 1
        d = demand.get(str(iid))
        dpd = sizing(d)
        cover = round(s["qty"] / dpd, 1) if dpd else None
        # your measured share, else the one assumed from the competing listings (25% at most), as My Items
        cover_you = round(s["qty"] / (dpd * share(d)), 1) if dpd else None
        items.append({"item_id": iid, "name": it.get("name"), "quality": it.get("quality"), "qty": s["qty"],
                      "on_ah": s["on_ah"], "held_recorded_at": s["observed_at"],
                      "unit_value": unit, "value_basis": basis, "price_day": p["day"] if p else None,
                      "value": unit * s["qty"] if unit else None,
                      "sizing_per_day": dpd, "demand_label": d.get("label") if d else None,
                      "days_of_cover": cover, "days_of_cover_you": cover_you,
                      "share": share(d) if d else None, "share_basis": share_label(d) if d else None,
                      "overstocked": cover_you is not None and cover_you > OVERSTOCK_DAYS,
                      "no_demand_seen": basis == "AH" and d is not None and not dpd, **external_keys(d)})
    items.sort(key=lambda e: -(e["value"] or 0))

    try:
        ft = flip_track(svc, days)
    except Exception as e:  # noqa: BLE001 - no mail data yet must not break the page
        ft = {"flips": [], "open": [], "removed": [], "error": str(e)}
    try:
        ct = craft_track(svc, days)
    except Exception as e:  # noqa: BLE001
        ct = {"sales": [], "open": [], "removed": [], "error": str(e)}

    aged = []
    for p in ft.get("open", []):
        aged.append({"source": "flip", "item_id": p["item_id"], "name": p.get("name"), "qty": p["qty"],
                     "cost": p.get("cost"), "since": p.get("oldest"), "days_held": p.get("days_held"),
                     "expected_profit": p.get("expected_profit"), "on_ah": p.get("on_ah", 0)})
    for p in ct.get("open", []):
        cost = p["avg_cost"] * p["qty"] if p.get("avg_cost") is not None else None
        aged.append({"source": "craft", "item_id": p["item_id"], "name": p.get("name"), "qty": p["qty"],
                     "cost": cost, "since": p.get("oldest"),
                     "days_held": round((now - p["oldest"]) / DAY_MS, 1) if p.get("oldest") else None,
                     "expected_profit": p.get("expected_profit"), "on_ah": p.get("on_ah", 0)})
    for a in aged:
        a["aged"] = a["days_held"] is not None and a["days_held"] > AGED_DAYS
    aged.sort(key=lambda a: -(a["days_held"] or 0))

    flips = ft.get("flips", [])
    removed = (ft.get("removed") or []) + (ct.get("removed") or [])

    def removals(reason: str) -> list[dict]:
        return [{"qty": x.get("qty"), "cost": x.get("cost"), "proceeds": x.get("value"), "profit": x.get("result")}
                for x in removed if x.get("reason") == reason and (x.get("qty") or 0) > 0]
    strategies = [
        _strategy("flip", "Flip (buy and resell on the same house)", [f for f in flips if f["kind"] == "resale"],
                  days_key="days_held"),
        _strategy("cross_ah", "Cross-AH (Neutral ⇄ faction)", [f for f in flips if f["kind"] == "flip"],
                  days_key="days_held"),
        _strategy("craft", "Craft and sell", ct.get("sales", []), days_key="days"),
        _strategy("vendor", "Vendored", removals("vendored")),
        _strategy("disenchant", "Disenchanted", removals("disenchanted")),
    ]
    stuck = [e for e in items if e["overstocked"] and e["value"]]
    return add_credits({
        "market": market_id, "days": days, "share": SHARE, "share_floor": SHARE_FLOOR, "overstock_days": OVERSTOCK_DAYS, "aged_days": AGED_DAYS,
        "items": items, "aged": aged, "strategies": strategies,
        "summary": {"items": len(items), "value": sum(e["value"] or 0 for e in items), "unvalued_items": unvalued,
                    "overstocked_items": len(stuck), "overstocked_value": sum(e["value"] for e in stuck),
                    "aged_positions": sum(1 for a in aged if a["aged"]),
                    "aged_cost": sum(a["cost"] or 0 for a in aged if a["aged"]),
                    "open_cost": sum(a["cost"] or 0 for a in aged),
                    "held_recorded_at": max((s["observed_at"] for s in stock.values()), default=None)},
        "notes": [f"days of cover = what you hold ÷ the house's sizing demand (low end of its 80% range); 'at your "
                  f"share' uses your measured share of those sales where you have sales; else an assumed share: an equal split "
                  f"with the item's listings at the house (1 / (listings + 1)), at most {SHARE:.0%} and at least "
                  f"{SHARE_FLOOR:.0%} (sellers can't be told apart in Blizzard's data, so listings stand in for "
                  f"competitors); over {OVERSTOCK_DAYS} days at your share = overstocked",
                  "values: the house's latest daily market value (last 30 days; date shown), else the vendor price. "
                  "My Items values at the current market value, so the two can differ",
                  "what you hold: characters that can sell at this house (realm and faction), as My Items",
                  f"aged stock: Flip and Craft Tracker positions not sold yet; over {AGED_DAYS} days = aged",
                  f"returns: realised over the last {days} days from your auction mail and the removals you entered "
                  "in the trackers (vendored, disenchanted: what you got back minus what the units cost)"],
    }, items)

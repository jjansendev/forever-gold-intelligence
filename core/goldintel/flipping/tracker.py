"""Flip tracker: your flips between houses, from the auction mail the addon reads.

Every AH purchase (mail from the house you bought at) opens a lot. Every sale is matched to your
oldest open lots of that item, lots from ANOTHER house first (a Neutral <-> faction flip), then lots
from the same house (a resale). Matched units are realised flips: cost, what the sale paid after the
cut, profit, days held. Sales with no lot behind them (things you farmed or crafted) are ignored.

What's left is your open positions: bought, not sold yet. They're capped at what your characters
still hold (bags, bank, mail, your auctions) when the addon recorded that after the purchase, so
items you used or vendored drop out. Each open position gets the best house to sell at now: its
usual (30-day median) price there after that house's cut, versus what you paid.
"""
from __future__ import annotations

from collections import defaultdict, deque

DAY_MS = 86_400_000


def _faction(market_id: str | None, repo=None) -> str | None:
    """The house's side: from the id's suffix, else (Blizzard-numbered houses, forever.us.house-NNN) from
    the market table, so those houses are considered as places to sell too (TAB-APPC-020)."""
    tail = (market_id or "").rsplit(".", 1)[-1]
    if tail in ("horde", "alliance", "neutral"):
        return tail
    mk = repo.get_market(market_id) if repo is not None and market_id else None
    f = getattr(mk, "faction", None) or ("neutral" if getattr(mk, "house_type", None) == "neutral" else None)
    return f if f in ("horde", "alliance", "neutral") else None


def _proceeds(r: dict) -> int | None:
    """What a sale earned: price minus the AH cut. The deposit comes back with the sale mail, so it
    nets out; when only the mail's money is known, take the returned deposit off."""
    if r["gross"] is not None and r["cut"] is not None:
        return r["gross"] - r["cut"]
    if r["net"] is not None:
        return r["net"] - (r["deposit"] or 0)
    return None


REASONS = {"used": "used / consumed", "disenchanted": "disenchanted", "vendored": "sold to a vendor",
           "gifted": "given away / guild", "crafted": "used in a craft", "lost": "lost / deleted", "other": "other"}


def match(rows: list[dict], removed: list | None = None) -> tuple[list[dict], dict[int, list[dict]]]:
    """rows: auction_mail purchases and sales (and your removals, kind 'removal'), oldest first.
    -> (realised flips, open lots per item); removals taken off lots are appended to `removed`."""
    lots: dict[int, deque] = defaultdict(deque)
    flips: list[dict] = []
    for r in rows:
        iid, qty = r["item_id"], r["quantity"]
        if r["kind"] == "removal":
            left, cost = qty, 0.0
            for lot in lots.get(iid, ()):                 # oldest first, any house
                take = min(left, lot["qty"])
                lot["qty"] -= take
                left -= take
                cost += lot["unit"] * take
                if left <= 0:
                    break
            if removed is not None:
                removed.append({"removal_id": r.get("removal_id"), "de_event_id": r.get("de_event_id"), "item_id": iid, "name": r.get("item_name"),
                                "qty": qty - left, "asked": qty, "reason": r.get("reason"), "note": r.get("note"),
                                "cost": round(cost), "value": r.get("value") or 0,
                                "result": round((r.get("value") or 0) - cost), "at": r["occurred_at"]})
            while lots.get(iid) and lots[iid][0]["qty"] <= 0:
                lots[iid].popleft()
            continue
        if r["kind"] == "purchase":
            if r["gross"]:
                lots[iid].append({"house": r["market_id"], "qty": qty, "unit": r["gross"] / qty, "at": r["occurred_at"],
                                  "name": r["item_name"]})
            continue
        got = _proceeds(r)
        if got is None or not lots.get(iid):
            continue
        unit_net = got / qty
        left = qty
        for same in (False, True):                     # other houses first, then the same house
            for lot in list(lots[iid]):
                if left <= 0:
                    break
                if (lot["house"] == r["market_id"]) != same or lot["qty"] <= 0:
                    continue
                take = min(left, lot["qty"])
                lot["qty"] -= take
                left -= take
                cost, earned = lot["unit"] * take, unit_net * take
                flips.append({"item_id": iid, "name": r["item_name"] or lot["name"], "qty": take,
                              "bought_at": lot["house"], "sold_at": r["market_id"],
                              "kind": "resale" if same else "flip", "cost": round(cost), "proceeds": round(earned),
                              "profit": round(earned - cost), "roi": round((earned - cost) / cost, 4) if cost else None,
                              "bought": lot["at"], "sold": r["occurred_at"],
                              "days_held": round((r["occurred_at"] - lot["at"]) / DAY_MS, 1)})
        while lots[iid] and lots[iid][0]["qty"] <= 0:
            lots[iid].popleft()
    open_lots = {i: [l for l in q if l["qty"] > 0] for i, q in lots.items() if any(l["qty"] > 0 for l in q)}
    return flips, open_lots


def track(svc, days: int = 60, value_open: bool = True) -> dict:
    """value_open False: open positions are not priced (no 'sell' / expected profit): the Disenchant
    Tracker only needs the lots and the removals."""
    from ..disenchanting.removals import de_removals
    from ..market.analysis import analyse_item
    from ..fees import cut_rate
    repo = svc.repo
    now = svc.clock()
    since = now - days * DAY_MS
    # lots are matched over ALL your mail (TAB-APPC-005): the look-back only picks which realised flips are
    # listed. Matching inside the window made held items vanish, profits change and removals read "0".
    rows = repo.query(
        "SELECT kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, deposit, net FROM auction_mail "
        "WHERE kind IN ('purchase','sale') AND item_id IS NOT NULL AND market_id IS NOT NULL "
        "ORDER BY occurred_at, mail_id")
    rows += [{"kind": "removal", "occurred_at": x["created_at"], "market_id": None, "item_id": x["item_id"],
              "item_name": None, "quantity": x["quantity"], "removal_id": x["removal_id"], "reason": x["reason"],
              "note": x["note"], "value": x["value"], "de_event_id": x.get("de_event_id")}
             for x in repo.query("SELECT * FROM tracker_removal WHERE tracker='flip'") + de_removals(repo, "flip")]
    rows.sort(key=lambda r: (r["occurred_at"], r["kind"] == "removal"))
    removed: list[dict] = []
    flips, open_lots = match(rows, removed)
    flips = [f for f in flips if f["sold"] >= since]          # sold in the look-back
    # disenchants of items you bought (addon): taken off automatically, listed apart from your own removals
    de_removed = [x for x in removed if x.get("de_event_id") is not None]
    removed = [x for x in removed if x.get("de_event_id") is None]

    # what you still hold, and when that was recorded (latest snapshot per character and place)
    held: dict[int, dict] = defaultdict(lambda: {"qty": 0, "on_ah": 0, "at": 0})
    for r in repo.query(
            """SELECT s.item_id, s.location, s.quantity, s.observed_at FROM inventory_snapshot s
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at"""):
        h = held[r["item_id"]]
        h["qty"] += r["quantity"]
        h["at"] = max(h["at"], r["observed_at"])
        if r["location"] == "auctions":
            h["on_ah"] += r["quantity"]
    markets = [r["market_id"] for r in repo.query("SELECT market_id FROM market WHERE provisional=0")]
    names = svc.names([str(i) for i in open_lots])
    positions = []
    for iid, ls in open_lots.items():
        qty = sum(l["qty"] for l in ls)
        newest = max(l["at"] for l in ls)
        h = held.get(iid)
        gone = 0
        if h is None or h["at"] > newest:            # inventory recorded after the last purchase: trust it
            have = h["qty"] if h else 0
            if have < qty:
                gone, qty = qty - have, have
        if qty <= 0:
            continue
        cost = sum(l["unit"] * l["qty"] for l in ls)
        avg = cost / sum(l["qty"] for l in ls)
        houses = {l["house"] for l in ls}
        best = None
        for m in (markets if value_open else []):
            if _faction(m, repo) is None or m in houses or m.rsplit(".", 1)[0] != next(iter(houses)).rsplit(".", 1)[0]:
                continue
            a = analyse_item(repo, svc.h, m, str(iid), now)
            usual = a.hist_median_30d or (a.market_value if a.live else None)
            if not usual:
                continue
            cut = cut_rate(svc.house_type(m))
            net = usual * (1 - cut)
            if not best or net > best["net_unit"]:
                best = {"market_id": m, "usual": round(usual), "net_unit": round(net), "cut_rate": cut,
                        "cheapest_now": a.current_min if a.live else None, "demand_per_day": a.demand.get("units_per_day")}
        positions.append({"item_id": iid, "name": names.get(str(iid)) or ls[0]["name"], "qty": qty, "avg_cost": round(avg),
                          "cost": round(avg * qty), "bought_at": sorted(houses), "oldest": min(l["at"] for l in ls),
                          "days_held": round((now - min(l["at"] for l in ls)) / DAY_MS, 1),
                          "on_ah": (h or {}).get("on_ah", 0), "used_or_vendored": gone, "sell": best,
                          "expected_profit": round((best["net_unit"] - avg) * qty) if best else None})
    positions.sort(key=lambda p: -(p["expected_profit"] if p["expected_profit"] is not None else -1e18))
    cross = [f for f in flips if f["kind"] == "flip"]
    flips.sort(key=lambda f: -f["sold"])

    def summary(fs: list[dict]) -> dict:
        cost = sum(f["cost"] for f in fs)
        return {"flips": len(fs), "units": sum(f["qty"] for f in fs), "cost": cost, "profit": sum(f["profit"] for f in fs),
                "roi": round(sum(f["profit"] for f in fs) / cost, 4) if cost else None,
                "avg_days_held": round(sum(f["days_held"] * f["qty"] for f in fs) / max(1, sum(f["qty"] for f in fs)), 1) if fs else None,
                "wins": sum(1 for f in fs if f["profit"] > 0)}
    rnames = svc.names([str(x["item_id"]) for x in removed])
    for x in removed:
        x["name"] = rnames.get(str(x["item_id"]))
    removed.sort(key=lambda x: -x["at"])
    return {"days": days, "cross": summary(cross), "all": summary(flips), "flips": flips[:500], "open": positions,
            "removed": removed, "removed_cost": sum(x["cost"] for x in removed),
            "de_removed": de_removed,
            "removed_result": sum(x["result"] for x in removed), "reasons": REASONS,
            "open_cost": sum(p["cost"] for p in positions),
            "open_expected": sum(p["expected_profit"] or 0 for p in positions),
            "notes": ["from your auction mail (addon 0.7.0+): only what you bought or sold through the AH and opened "
                      "the mail for", "sales are matched to your oldest purchases, from another house first",
                      "open positions shrink to what your characters still hold once the addon has recorded your bags "
                      "after the purchase", "disenchants the addon recorded take those units off automatically (Disenchant "
                      "Tracker)", "expected profit uses the usual (30-day median) price there after that "
                      "house's cut: an estimate"]}

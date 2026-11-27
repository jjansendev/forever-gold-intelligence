"""Capital-time ranking and position sizing for a limited bankroll.

Three things, all shown with their inputs so nothing is a black box:

1. Profit per gold per day: expected profit / (capital tied up x expected days to sell). A 10% flip
   that sells in a day beats a 40% flip that takes a week. Rows with no days-to-sell estimate are
   ranked after the rest (their speed is unknown, not zero).
2. Quarter-Kelly sizing. For a trade that gains `b` (its expected return) with probability `p` and
   loses `a` (a fraction of the capital) otherwise, the Kelly fraction of the bankroll is
   f* = p/a - (1-p)/b. Full Kelly is very sensitive to a wrong p, so we use a quarter of it, and
   cap it per item and per item group (class/subclass, e.g. all herbs), because items in a group
   move together.
3. Test buys. An item you've never sold, or any trade while the win probability is only the default,
   gets a small first quantity (about a day of your share of its sales) instead of the full size.

The win probability and the loss size come from your own realised trades (flip tracker / craft
tracker, from auction mail). With fewer than MIN_TRADES trades the stated defaults are used and
labelled as such. The bankroll is your liquid gold from the latest gold snapshot of each character
(no estimate: if there's no snapshot the bankroll is unknown and must be entered).
"""
from __future__ import annotations

import math

KELLY_FRACTION = 0.25
MIN_TRADES = 20                 # realised trades before the win probability is measured, not assumed
MIN_LOSSES = 5                  # losing trades before the loss size is measured
DEFAULT_WIN_PROB = 0.5          # conservative: a coin flip
DEFAULT_LOSS = 0.35             # conservative: a losing trade loses 35% of what it cost
MAX_ITEM_PCT = 0.10             # of the bankroll, per item
MAX_GROUP_PCT = 0.30            # of the bankroll, per item group (class/subclass)
MIN_DAYS = 0.5                  # nothing sells faster than this in the maths (avoids dividing by ~0)
Z80 = 1.2816                    # one-sided 90% / two-sided 80% normal quantile


def wilson_lower(wins: int, n: int, z: float = Z80) -> float | None:
    if n <= 0:
        return None
    ph = wins / n
    den = 1 + z * z / n
    centre = ph + z * z / (2 * n)
    margin = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))
    return max(0.0, (centre - margin) / den)


def win_estimate(returns: list[float], source: str) -> dict:
    """returns: realised return (profit / cost) of each past trade. Uses the lower end of an 80%
    interval for p (sizing on the low end), and the average loss of losing trades for a."""
    n = len(returns)
    wins = sum(1 for r in returns if r > 0)
    losses = [-r for r in returns if r <= 0]
    out = {"trades": n, "wins": wins, "source": source, "min_trades": MIN_TRADES}
    if n >= MIN_TRADES:
        out.update(p=round(wilson_lower(wins, n), 3), p_observed=round(wins / n, 3), p_basis="measured",
                   p_label=f"{wins} of your {n} {source} made money; sized on the low end of the 80% range")
    else:
        out.update(p=DEFAULT_WIN_PROB, p_observed=round(wins / n, 3) if n else None, p_basis="default",
                   p_label=f"default {DEFAULT_WIN_PROB:.0%}: only {n} of your {source} recorded "
                           f"(needs {MIN_TRADES}); a conservative assumption, not a measurement")
    if len(losses) >= MIN_LOSSES:
        out.update(loss=round(min(1.0, sum(losses) / len(losses)), 3), loss_basis="measured",
                   loss_label=f"your {len(losses)} losing {source} lost {sum(losses) / len(losses):.0%} on average")
    else:
        out.update(loss=DEFAULT_LOSS, loss_basis="default",
                   loss_label=f"default {DEFAULT_LOSS:.0%} of the cost on a losing trade (only {len(losses)} "
                              f"losing {source} recorded, needs {MIN_LOSSES})")
    return out


def kelly(p: float, b: float, a: float) -> float:
    """Kelly fraction for: gain b (fraction) with probability p, else lose a (fraction). >= 0."""
    if b <= 0 or a <= 0:
        return 0.0
    return max(0.0, p / a - (1 - p) / b)


def per_gold_day(profit: float | None, capital: float | None, days: float | None) -> float | None:
    if profit is None or not capital or capital <= 0 or days is None:
        return None
    return profit / (capital * max(MIN_DAYS, days))


def size(rows: list[dict], bankroll: int | None, est: dict, *, kelly_fraction: float = KELLY_FRACTION,
         max_item_pct: float = MAX_ITEM_PCT, max_group_pct: float = MAX_GROUP_PCT) -> dict:
    """rows: {key, name, group, unit_cost, units, profit (for all units), days (to sell all units),
    proven (you've sold this item before)}. Adds per-row metrics and a suggested quantity; returns
    the rows ranked by profit per gold per day, with the totals and caps used."""
    p, a = est["p"], est["loss"]
    out = []
    for r in rows:
        units, unit = r.get("units") or 0, r.get("unit_cost") or 0
        cost = unit * units
        roi = (r["profit"] / cost) if cost > 0 and r.get("profit") is not None else None
        ppgd = per_gold_day(r.get("profit"), cost, r.get("days"))
        edge = (p * roi - (1 - p) * a) if roi is not None else None
        f = kelly(p, roi, a) * kelly_fraction if roi is not None else 0.0
        out.append({**r, "cost": round(cost), "roi": round(roi, 4) if roi is not None else None,
                    "profit_per_gold_day": round(ppgd, 5) if ppgd is not None else None,
                    "edge": round(edge, 4) if edge is not None else None,
                    "kelly_full": round(f / kelly_fraction, 4) if kelly_fraction else 0.0,
                    "kelly_used": round(f, 4)})
    out.sort(key=lambda x: (x["profit_per_gold_day"] is None, -(x["profit_per_gold_day"] or 0), -(x.get("profit") or 0)))
    left = bankroll or 0
    group_left: dict = {}
    item_cap = int((bankroll or 0) * max_item_pct)
    group_cap = int((bankroll or 0) * max_group_pct)
    for x in out:
        unit, units = x.get("unit_cost") or 0, x.get("units") or 0
        x["suggested_units"], x["suggested_cost"], x["test_buy"], x["limited_by"] = 0, 0, False, None
        if not bankroll or unit <= 0 or units <= 0:
            x["limited_by"] = "bankroll unknown" if not bankroll else "no units"
            continue
        g = x.get("group") or "other"
        gl = group_left.setdefault(g, group_cap)
        caps = {"per-item cap": item_cap, "group cap": gl, "bankroll left": left, "units worth buying": unit * units}
        hard = min(caps.values())
        measured = est["p_basis"] == "measured"
        # about one day of this row's sales (or 1 unit when its speed is unknown)
        test = max(1, math.ceil(units / max(1.0, x["days"]))) if x.get("days") else 1
        if x["kelly_used"] <= 0:
            if measured:
                x["suggested_units"], x["limited_by"] = 0, "no edge at your measured odds"
                continue
            n, why = min(test, int(hard // unit)), "test buy"
            x["test_buy"] = True
            x["test_reason"] = ("at the default odds the expected gain doesn't cover the expected loss: "
                                "a test quantity only, to learn whether it sells")
        else:
            caps["quarter-Kelly"] = int(x["kelly_used"] * bankroll)
            why = min(caps, key=caps.get)
            n = int(caps[why] // unit)
            if (not measured or not x.get("proven")) and n > 0:
                x["test_buy"] = True
                x["test_reason"] = ("you haven't sold this item yet" if not x.get("proven") else
                                    "your win rate isn't measured yet") + ": buy about a day's worth first, more once it sells"
                if test < n:
                    n, why = test, "test buy"
                    x["full_units"] = int(caps[min(caps, key=caps.get)] // unit)
        n = max(0, n)
        x["suggested_units"], x["suggested_cost"], x["limited_by"] = n, int(n * unit), why
        left -= n * unit
        group_left[g] = gl - n * unit
    spent = sum(x["suggested_cost"] for x in out)
    return {"rows": out, "bankroll": bankroll, "spent": spent, "left": (bankroll or 0) - spent,
            "expected_profit": round(sum((x["profit"] or 0) * x["suggested_units"] / x["units"]
                                         for x in out if x.get("units") and x["suggested_units"])),
            "kelly_fraction": kelly_fraction, "max_item_pct": max_item_pct, "max_group_pct": max_group_pct,
            "per_item_cap": item_cap, "per_group_cap": group_cap, "estimate": est}


# ── inputs from the database ─────────────────────────────────────────────────
def bankroll(repo) -> dict:
    """Liquid gold: each character's latest gold snapshot, summed. Never estimated."""
    from ..ledger.ledger import balances
    rows = [b for b in balances(repo) if b.get("copper") is not None]
    if not rows:
        return {"copper": None, "observed_at": None, "characters": 0,
                "note": "no gold snapshot yet: log in with the addon, or enter a bankroll"}
    return {"copper": sum(b["copper"] for b in rows), "observed_at": min(b["observed_at"] for b in rows),
            "newest_at": max(b["observed_at"] for b in rows), "characters": len(rows),
            "note": f"sum of the latest gold snapshot of {len(rows)} character(s) (gold in bags only: "
                    "items, bank and auctions aren't counted)"}


def flip_history(repo, since: int = 0) -> list[float]:
    from .tracker import match
    rows = repo.query(
        "SELECT kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, deposit, net FROM auction_mail "
        "WHERE kind IN ('purchase','sale') AND item_id IS NOT NULL AND market_id IS NOT NULL AND occurred_at>=? "
        "ORDER BY occurred_at, mail_id", (since,))
    flips, _ = match(rows)
    return [f["roi"] for f in flips if f.get("roi") is not None]


def craft_history(svc) -> list[float]:
    from ..crafting.tracker import track
    try:
        t = track(svc, 365)
    except Exception:  # noqa: BLE001 - no recipe database etc.: no history
        return []
    return [s["roi"] for s in t.get("sales", []) if s.get("roi") is not None]


def sold_items(repo) -> set[int]:
    return {r["item_id"] for r in repo.query(
        "SELECT DISTINCT item_id FROM auction_mail WHERE kind='sale' AND item_id IS NOT NULL")}


def groups(repo, item_ids) -> dict[int, str]:
    ids = sorted({int(i) for i in item_ids if i is not None})
    out: dict[int, str] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for r in repo.query(f"SELECT item_id, class_id, subclass_id FROM item WHERE item_id IN ({','.join('?' * len(chunk))})",
                            tuple(chunk)):
            if r["class_id"] is not None:
                out[r["item_id"]] = f"{r['class_id']}.{r['subclass_id'] if r['subclass_id'] is not None else '?'}"
    return out


GROUP_NAMES = {"7": "Trade goods", "0": "Consumables", "2": "Weapons", "4": "Armour", "5": "Reagents",
               "9": "Recipes", "15": "Miscellaneous", "1": "Containers", "3": "Gems", "6": "Projectiles", "12": "Quest"}


def group_label(g: str | None) -> str:
    if not g or g == "other":
        return "unknown type"
    c, _, s = g.partition(".")
    return f"{GROUP_NAMES.get(c, 'class ' + c)} / subclass {s}"


# ── adapters: the app's opportunity lists -> rows ────────────────────────────
def _iid(key) -> int | None:
    try:
        return int(str(key).split("|")[0])
    except ValueError:
        return None


def rows_from_flips(opps: list[dict]) -> list[dict]:
    return [{"key": o["item_key"], "item_id": _iid(o["item_key"]), "name": o.get("name"), "units": o["units_available"],
             "unit_cost": o["acquisition_cost"] / o["units_available"] if o["units_available"] else 0,
             "profit": o["expected_net_profit"], "days": o.get("est_days_to_sell"), "risk": o.get("risk"),
             "provisional": o.get("provisional", False), "demoted": o.get("demoted")} for o in opps]


def rows_from_cross(opps: list[dict]) -> list[dict]:
    return [{"key": f"{o['item_key']}|{o['direction']}", "item_id": _iid(o["item_key"]), "name": o.get("name"),
             "direction": o["direction"], "units": o["units"], "unit_cost": o["cost"] / o["units"] if o["units"] else 0,
             "profit": o["profit"], "days": (o.get("sell_demand") or {}).get("days_to_sell"), "risk": o.get("risk"),
             "check": bool(o.get("roi", 0) >= 3)} for o in opps]


def rows_from_crafts(crafts: list[dict]) -> list[dict]:
    """Budget-plan crafts: capital = the materials, units = crafts."""
    return [{"key": str(c["recipe_id"]), "item_id": c.get("output_item"), "name": c["name"], "units": c["crafts"],
             "unit_cost": c["cost"] / c["crafts"] if c["crafts"] else 0, "profit": c["profit"],
             "days": c.get("days_to_sell"), "recipe_id": c["recipe_id"]} for c in crafts]


def rank(svc, rows: list[dict], kind: str, *, bankroll_override: int | None = None, **caps) -> dict:
    """kind: 'flips' (flip tracker history) or 'crafts' (craft tracker history)."""
    repo = svc.repo
    est = win_estimate(flip_history(repo) if kind == "flips" else craft_history(svc), kind)
    bank = bankroll(repo)
    used = bankroll_override if bankroll_override and bankroll_override > 0 else bank["copper"]
    sold = sold_items(repo)
    grp = groups(repo, [r.get("item_id") for r in rows])
    for r in rows:
        r["group"] = grp.get(r.get("item_id")) or "other"
        r["group_label"] = group_label(r["group"])
        r["proven"] = r.get("item_id") in sold
    res = size(rows, used, est, **caps)
    res["bankroll_source"] = "entered" if used != bank["copper"] else "gold snapshot"
    res["gold_snapshot"] = bank
    res["notes"] = [
        "profit per gold per day = expected profit / (gold tied up x expected days to sell); rows without a "
        "days-to-sell estimate are listed after the rest",
        f"size = {res['kelly_fraction']:g} x Kelly (f* = p/a - (1-p)/b, b = the row's expected return, "
        f"p = win probability, a = loss on a losing trade), capped at {res['max_item_pct']:.0%} of the bankroll per "
        f"item and {res['max_group_pct']:.0%} per item group (class/subclass)",
        f"win probability: {est['p_label']}", f"loss size: {est['loss_label']}",
        "expected profit and days to sell are estimates from the latest scan; deposits are not included",
    ]
    return res

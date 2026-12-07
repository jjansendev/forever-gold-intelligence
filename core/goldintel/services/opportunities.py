"""The Opportunities board: every strategy's best trades on one list, ranked by the same measure.

Flips, Neutral <-> Faction, crafting, disenchanting, vendor flips (both ways), swing trades and shuffles each
have their own page and columns. Here every row is reduced to the same few numbers so they can be compared:

  cost       gold tied up (the buy, or the materials), copper
  profit     expected net profit after the AH cut, deposits, market impact and expected unsold units, copper
  days       expected days until the gold is back (sold), at least MIN_DAYS (a trip to the AH takes time)
  gpd        profit / days: gold per day the trade earns
  gpd        (the default ranking)
  gpd_k      gpd per 1,000 gold tied up: how hard the gold works (the ranking when gold is short)
  conf       the row's own confidence (0-1), from its page
  p10        a worse-case profit (see worst_case): what you'd make if prices and sales come in at the low end

plus a one-line plan, where to buy and sell, and a cart line (except crafts and shuffles, which link to their
page: their carts are recipes' reagents). Each figure comes from the strategy's own page, unchanged; the board
only puts them side by side. Estimates, never guarantees.

The board is built once per new data (the cache warmer builds it with the other main pages) and the last
build per house is kept in opportunity_snapshot, so it opens at once even right after the app starts, and
the in-game data file reads it instead of computing it again.
"""
from __future__ import annotations

import json
import math
from typing import Any, Callable

MIN_DAYS = 0.25            # 6 h: nothing comes back faster than a trip to the AH and a sale
SHARE = 0.25               # your share of a market's sales when the row doesn't say (the pages' default)
MAX_ROWS = 300
KINDS = ("flip", "cross", "craft", "disenchant", "vendor_ah", "ah_vendor", "swing", "shuffle")
LABELS = {"flip": "Flip", "cross": "Neutral ⇄ Faction", "craft": "Craft", "disenchant": "Disenchant",
          "vendor_ah": "Vendor → AH", "ah_vendor": "AH → vendor", "swing": "Swing", "shuffle": "Shuffle"}
PAGES = {"flip": "flipping", "cross": "crossah", "craft": "crafting", "disenchant": "disenchant",
         "vendor_ah": "vendorflips", "ah_vendor": "vendorflips", "swing": "swing", "shuffle": "shuffles"}


def _num(v, d=0.0) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else d
    except (TypeError, ValueError):
        return d


def _days_to_sell(units: float, demand: dict | None, share: float | None = None) -> float | None:
    """Units / (your share of the low-end sales rate); None when the row has no demand figure."""
    if not demand or units <= 0:
        return None
    rate = demand.get("sizing_per_day") or demand.get("units_per_day")
    rate = _num(rate)
    if rate <= 0:
        return None
    return units / (rate * (share or SHARE))


def worst_case(profit: float, cost: float, conf: float, vol: float | None = None, days: float = 1.0) -> int:
    """A worse-case profit (about the 10th percentile): the sale price lower by ~1.28 standard deviations of
    the price over the holding time (volatility per day x sqrt(days)), and the lower the row's confidence the
    wider. vol None: 10% a day (the pages' typical day-to-day move). An estimate of the downside, not a bound."""
    revenue = profit + cost
    v = 0.10 if vol is None or vol <= 0 else min(float(vol), 1.0)
    spread = 1.2816 * v * math.sqrt(max(days, MIN_DAYS)) * (1.0 + (1.0 - max(0.0, min(conf, 1.0))))
    return int(round(revenue * (1.0 - min(spread, 0.9)) - cost))


def _row(kind: str, key: str, name: str | None, *, cost: float, profit: float, days: float | None, conf: float,
         plan: str, buy_at: str, sell_at: str, qty: float, cart: dict | None, vol: float | None = None,
         days_note: str | None = None, extra: dict | None = None) -> dict | None:
    cost, profit = _num(cost), _num(profit)
    if cost <= 0 or profit <= 0:
        return None
    d = max(MIN_DAYS, _num(days, 1.0)) if days is not None else 1.0
    gpd = profit / d
    return {"id": f"{kind}:{key}:{buy_at}>{sell_at}", "kind": kind, "label": LABELS[kind], "page": PAGES[kind],
            "item_key": str(key), "name": name, "cost": int(round(cost)), "profit": int(round(profit)),
            "roi": round(profit / cost, 4), "days": round(d, 2), "days_note": days_note or (None if days is not None else "assumed 1 day"),
            "gpd": int(round(gpd)), "gpd_k": round(gpd / cost * 1000, 1), "conf": round(_num(conf), 3),
            "p10": worst_case(profit, cost, _num(conf), vol, d), "qty": qty, "plan": plan, "buy_at": buy_at,
            "sell_at": sell_at, "cart": cart, **(extra or {})}


def _money(c: float) -> str:
    c = int(round(c))
    g, s, cc = c // 10000, (c // 100) % 100, c % 100
    return (f"{g}g " if g else "") + (f"{s}s " if s or g else "") + f"{cc}c"


def build(svc, market_id: str, kinds: tuple[str, ...] = KINDS) -> dict:
    """The board for one house: every strategy's rows on the same measure, most gold per day first."""
    rows: list[dict] = []
    errors: dict[str, str] = {}
    house = svc.house_type(market_id) if hasattr(svc, "house_type") else None

    def take(kind: str, fn: Callable[[], list[dict | None]]) -> None:
        if kind not in kinds:
            return
        try:
            got = [r for r in fn() if r]
        except Exception as e:  # noqa: BLE001 - one strategy failing never hides the others
            errors[kind] = str(e)[:200]
            return
        rows.extend(got)

    def flips() -> list:
        out = []
        from ..flipping.engine import saved_strategy        # the Flipping page's saved strategy (as the game)
        for o in svc.flips(market_id, saved_strategy(svc.repo)).get("opportunities", []):
            if o.get("demoted"):
                continue
            q = _num(o.get("units_available"))
            out.append(_row("flip", o["item_key"], o.get("name"), cost=o.get("acquisition_cost"),
                            profit=o.get("expected_net_profit"), days=o.get("est_days_to_sell"),
                            conf=o.get("conf", o.get("confidence")), qty=q, buy_at=market_id, sell_at=market_id,
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)}, relist at ~{_money(o.get('expected_resale_unit') or 0)}",
                            cart={"group": "flip", "item_key": o["item_key"], "q": int(q), "max": o.get("buy_below"),
                                  "from": market_id, "to": market_id, "sell": o.get("expected_resale_unit")}))
        return out

    def cross() -> list:
        out = []
        for o in svc.cross_ah(market_id).get("opportunities", []):
            if o.get("theoretical"):
                continue
            q = _num(o.get("units"))
            dts = _days_to_sell(q, o.get("sell_demand"))
            h = _num(o.get("horizon_days"), 3)
            days = min(dts, h) if dts is not None else h
            out.append(_row("cross", o["item_key"], o.get("name"), cost=o.get("cost"), profit=o.get("profit"),
                            days=days, conf=o.get("conf", o.get("confidence")), qty=q,
                            buy_at=o.get("buy_market"), sell_at=o.get("sell_market"),
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)} ({o.get('direction', '').split(' -> ')[0].title()}), "
                                 f"sell at ~{_money(o.get('sell_unit') or 0)} ({o.get('direction', '').split(' -> ')[-1].title()})",
                            cart={"group": "cross", "item_key": o["item_key"], "q": int(q),
                                  "max": o.get("buy_top") or o.get("buy_below"), "from": o.get("buy_market"),
                                  "to": o.get("sell_market"), "sell": o.get("sell_unit")}))
        return out

    def crafts() -> list:
        out = []
        for c in svc.crafting(market_id).get("all", []):
            if not c.get("complete") or c.get("known") is False:
                continue
            outs = c.get("outputs") or [{}]
            sell = outs[0].get("unit_value")
            # one day's worth of your share of its sales (the low end), at least one craft: a single craft that
            # sells in hours would otherwise rank as if it could be repeated without limit
            per_day = _num(c.get("demand_sizing")) * _num(c.get("demand_share"), SHARE)
            n = max(1, int(per_day))
            days = max(_num(c.get("est_days_to_sell")), (n / per_day) if per_day > 0 else 1.0)
            out.append(_row("craft", str(c["recipe_id"]), c.get("name"), cost=_num(c.get("material_cost")) * n,
                            profit=_num(c.get("profit")) * n, days=days, conf=c.get("conf", c.get("confidence")), qty=n,
                            vol=c.get("volatility"), buy_at=market_id, sell_at=market_id,
                            plan=f"Craft {n}x {c.get('name')} ({c.get('profession')}), {_money(c.get('material_cost') or 0)} of materials "
                                 f"each, sell at ~{_money(sell or 0)}",
                            cart=None, extra={"recipe_id": c["recipe_id"], "profession": c.get("profession")}))
        return out

    def disenchant() -> list:
        out = []
        for r in svc.disenchant_finder(market_id).get("rows", []):
            q = _num(r.get("units"))
            key = r.get("item_key") or str(r.get("item_id"))
            out.append(_row("disenchant", key, r.get("name"), cost=r.get("cost"), profit=r.get("profit"), days=None,
                            conf=r.get("conf", 0.5), qty=q, buy_at=market_id, sell_at=market_id,
                            days_note="assumed 1 day to sell the materials",
                            plan=f"Buy {int(q)} at ≤ {_money(r.get('buy_below') or 0)}, disenchant, sell the materials",
                            cart={"group": "disenchant", "item_key": key, "q": int(q), "max": r.get("buy_below"),
                                  "from": market_id, "to": "", "sell": r.get("de_net")}))
        return out

    def vendor() -> list:
        out = []
        v = svc.vendor_flips_both(market_id)
        for r in v.get("vendor_to_ah", []):
            q = _num(r.get("suggest_units"), 1)
            per_day = _num(r.get("sold_per_day")) * SHARE
            out.append(_row("vendor_ah", str(r["item_id"]), r.get("name"), cost=_num(r.get("vendor_price")) * q,
                            profit=_num(r.get("profit_per_unit")) * q, days=(q / per_day) if per_day > 0 else None,
                            conf=r.get("conf", 0.5), qty=q, buy_at="vendor", sell_at=market_id,
                            plan=f"Buy {int(q)} from a vendor at {_money(r.get('vendor_price') or 0)}, list at ~{_money(r.get('ah_value') or 0)}",
                            cart={"group": "vendor_ah", "item_key": str(r["item_id"]), "q": int(q), "max": r.get("vendor_price"),
                                  "from": "vendor", "to": market_id, "sell": r.get("ah_value")}))
        if not v.get("scan_stale"):
            for r in v.get("ah_to_vendor", []):
                q = _num(r.get("units"))
                out.append(_row("ah_vendor", str(r["item_id"]), r.get("name"), cost=r.get("cost"), profit=r.get("profit"),
                                days=MIN_DAYS, conf=r.get("conf", 0.6), qty=q, buy_at=market_id, sell_at="vendor",
                                days_note="a vendor buys at once",
                                plan=f"Buy {int(q)} at ≤ {_money(r.get('max_unit') or 0)}, sell to a vendor at {_money(r.get('vendor_sell') or 0)}",
                                cart={"group": "vendor", "item_key": str(r["item_id"]), "q": int(q),
                                      "max": math.ceil(_num(r.get("max_unit"))), "from": market_id, "to": "vendor",
                                      "sell": r.get("vendor_sell")}))
        return out

    def swing() -> list:
        out = []
        for o in svc.swing(market_id).get("opportunities", []):
            q = _num(o.get("units"))
            h = _num(o.get("horizon_days"), 3)
            out.append(_row("swing", o["item_key"], o.get("name"), cost=o.get("cost"), profit=o.get("expected_profit"),
                            days=h, conf=o.get("conf", o.get("prob_profit", 0.5)), qty=q, buy_at=market_id, sell_at=market_id,
                            plan=f"Buy {int(q)} at ≤ {_money(o.get('buy_below') or 0)}, sell in {int(h)} days at ~{_money(o.get('expected_sell') or 0)}",
                            cart={"group": "swing", "item_key": o["item_key"], "q": int(q), "max": o.get("buy_below"),
                                  "from": market_id, "to": market_id, "sell": o.get("expected_sell")}))
        return out

    def shuffles() -> list:
        out = []
        d = svc.shuffles(market_id)
        names = d.get("names") or {}
        for s in d.get("shuffles", []):
            start = s.get("start_item")
            nm = names.get(str(start)) or names.get(start) if isinstance(names, dict) else None
            dem = _num((s.get("demand") or {}).get("units_per_day") if isinstance(s.get("demand"), dict) else s.get("demand"))
            out.append(_row("shuffle", str(start), nm, cost=s.get("spend_per_run"), profit=s.get("profit_per_run"),
                            days=(1 / (dem * SHARE)) if dem > 0 else None, conf=s.get("conf", 0.5), qty=1,
                            buy_at=market_id, sell_at=market_id,
                            plan=f"Shuffle from {nm or start}: {s.get('steps', 1)} step(s), {_money(s.get('spend_per_run') or 0)} in, "
                                 f"+{_money(s.get('profit_per_run') or 0)} a run",
                            cart=None))
        return out

    take("flip", flips)
    take("cross", cross)
    take("craft", crafts)
    take("disenchant", disenchant)
    take("vendor_ah", vendor)          # both vendor directions in one pass
    take("swing", swing)
    take("shuffle", shuffles)
    adjust_measured(svc, rows)
    counts = {k: sum(1 for r in rows if r["kind"] == k) for k in KINDS}    # vendor() fills two kinds
    # predicted against actual (services/track_record.py): a strategy whose predictions came true only in part
    # is ranked on what it delivered, and the row says so
    from . import track_record
    rec = track_record.factors(svc.repo, svc.clock())
    for r in rows:
        f = rec.get(r["kind"])
        r["rank_gpd"] = r["gpd"]
        if f:
            r["record"] = f
            r["rank_gpd"] = int(round(r["gpd"] * f["factor"]))
    rows.sort(key=lambda r: (-r["rank_gpd"], -r["gpd_k"]))
    return {"market_id": market_id, "house": house, "rows": rows[:MAX_ROWS], "total": len(rows), "counts": counts,
            "errors": errors, "labels": LABELS, "track_record": rec,
            "measure": "gold per day: expected profit / days until sold (per 1,000g tied up: that / gold spent x 1000)",
            "notes": ["Every figure comes from the strategy's own page; the board only puts them side by side.",
                      "Days: until the gold is back (sold); at least 6 h. Disenchant rows assume 1 day to sell the materials.",
                      "Worst likely: the profit if the sale price comes in at the low end of its usual swings over the "
                      "holding time (wider when the row's confidence is low). An estimate, not a floor.",
                      "Crafts and shuffles open their page for the cart (their cart is the recipe's reagents)."]}


def adjust_measured(svc, rows: list[dict]) -> None:
    """What you actually sell at (market/selling.sell_ratios: your sales, else shared sales): a ratio under 1
    comes off the revenue of rows that sell on the AH; and the worst likely uses each item's own 30-day price
    swings (market/analysis volatility_30d) where the row didn't carry one."""
    from ..market.analysis import analyse_item
    from ..market.selling import sell_ratios
    now = svc.clock()
    by_market: dict[str, list[dict]] = {}
    for r in rows:
        if r["sell_at"] and r["sell_at"] != "vendor" and r["kind"] not in ("ah_vendor",):
            by_market.setdefault(r["sell_at"], []).append(r)
    for m, rs in by_market.items():
        try:
            ratios = sell_ratios(svc.repo, m, [r["item_key"] for r in rs if r["kind"] != "craft"], now)
        except Exception:  # noqa: BLE001 - a measure, never a reason to lose the board
            ratios = {}
        for r in rs:
            vol = r.pop("_vol", None)
            if vol is None and r["kind"] != "craft":
                try:
                    vol = analyse_item(svc.repo, svc.h, m, r["item_key"], now).volatility_30d
                except Exception:  # noqa: BLE001
                    vol = None
            got = ratios.get(r["item_key"])
            if got and got["ratio"] < 1:
                revenue = r["profit"] + r["cost"]
                r["profit_at_market"] = r["profit"]
                r["profit"] = int(round(r["profit"] - revenue * (1 - got["ratio"])))
                r["sell_ratio"], r["sell_ratio_basis"], r["sell_ratio_n"] = got["ratio"], got["basis"], got["n"]
                d = r["days"]
                r["gpd"] = int(round(r["profit"] / d))
                r["gpd_k"] = round(r["gpd"] / r["cost"] * 1000, 1) if r["cost"] else 0
                r["roi"] = round(r["profit"] / r["cost"], 4) if r["cost"] else None
            elif got:
                r["sell_ratio"], r["sell_ratio_basis"], r["sell_ratio_n"] = got["ratio"], got["basis"], got["n"]
            if vol is not None or got:
                r["p10"] = worst_case(r["profit"], r["cost"], r["conf"], vol, r["days"])
            if vol is not None:
                r["volatility"] = round(float(vol), 4)
    rows[:] = [r for r in rows if r["profit"] > 0]


# ── the stored copy (opportunity_snapshot) ──────────────────────────────────
def save(repo, market_id: str, board: dict, data_key: Any, now: int) -> None:
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT OR REPLACE INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
                  (market_id, now, json.dumps(data_key), json.dumps(board, separators=(",", ":"), default=str)))
        c.commit()
    except Exception:
        c.rollback()
        raise


def load(repo, market_id: str) -> dict | None:
    try:
        r = repo.one("SELECT built_at, data_key, body FROM opportunity_snapshot WHERE market_id=?", (market_id,))
    except Exception:  # noqa: BLE001 - before migration 14
        return None
    if not r:
        return None
    try:
        body = json.loads(r["body"])
    except ValueError:
        return None
    body["built_at"], body["data_key"] = r["built_at"], json.loads(r["data_key"] or "null")
    return body


def data_key(repo) -> list:
    """What the board was built from: the newest batch and the rollup version (the cache warmer's key)."""
    r = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                 "(SELECT value FROM user_setting WHERE key='rollup_version') v")
    return [r["b"], r["v"]] if r else [0, None]


def annotate_pooled(repo, board: dict, now: int) -> dict:
    """Mark rows whose buy house has a newer gap scan from other players (sources/shared_sales.py): `pooled` =
    the lowest price they saw, when, how many players, and whether it is above the row's buy limit (the deal may
    be gone). Added when the board is served, never stored: scans change every few minutes."""
    try:
        from ..sources.shared_sales import scans_for
    except Exception:  # noqa: BLE001
        return board
    by_house: dict[str, tuple[dict, int]] = {}
    for r in board.get("rows") or []:
        c = r.get("cart") or {}
        house, limit = c.get("from"), c.get("max")
        if not house or house == "vendor" or not limit:
            continue
        if house not in by_house:
            try:
                newest = repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND source!='ahfyi'",
                                  (house,))
                by_house[house] = (scans_for(repo, house, now), int((newest or {})["t"] or 0) if newest else 0)
            except Exception:  # noqa: BLE001 - before migration 16
                by_house[house] = ({}, 0)
        scans, newest_own = by_house[house]
        p = scans.get(str(r.get("item_key")).split(":")[0].split("|")[0])
        if not p or p["observed_at"] <= newest_own:
            continue
        r["pooled"] = {"unit": p["median_unit"], "at": p["observed_at"], "players": p["contributors"],
                       "above_limit": p["median_unit"] > float(limit)}
    return board

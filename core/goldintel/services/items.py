"""Services: item search, detail, sales, history and forecasts (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

import logging
import math

from ..fees import cut_rate
from ..flipping.engine import signal_for
from ..market.analysis import depth_costs, analyse_item, current_listings
from ..market.history import DAY_MS, MIN_MEDIAN_DAYS, epoch_day
from ..market.quote import TrustModel, combine as combine_quotes
from ..models import split_item_key

from ._common import ServicesPart, _potential, shared

log = logging.getLogger(__name__)


class ItemsMixin(ServicesPart):
    # ── items ───────────────────────────────────────────────────────────────
    @shared
    def search_items(self, market_id: str, q: str = "", limit: int = 100, offset: int = 0) -> list[dict]:
        """Items of a house, most listed first. `offset` pages through them (the Market Scanner loads the next
        `limit` rows on request): same order every time (ties by item key)."""
        today = epoch_day(self.clock())
        # each item's newest daily row: one grouped pass over the house's primary-key index, then one lookup per
        # item (perf, 2026-12: a correlated MAX(day) per row of the house read every day of every item, 0.66 s ->
        # 0.21 s on a 723k-row house). The same rows: one per item, at its newest day; the order is total.
        rows = self.repo.query(
            """SELECT p.item_key, p.market_value, p.units_listed, p.day, p.confidence, i.name, i.quality
               FROM (SELECT item_key k, MAX(day) d FROM price_daily WHERE market_id=? GROUP BY item_key) l
               CROSS JOIN price_daily p ON p.market_id=? AND p.item_key=l.k AND p.day=l.d
               LEFT JOIN item i ON i.item_id = CAST(p.item_key AS INTEGER)
               WHERE (?='' OR i.name LIKE ? OR p.item_key=?)
               ORDER BY p.units_listed DESC, p.item_key LIMIT ? OFFSET ?""",
            (market_id, market_id, q, f"%{q}%", q, int(limit), max(0, int(offset or 0))))
        out = []
        from ..market.prefetch import scope as _prefetch
        with _prefetch(self.repo, market_id, [r["item_key"] for r in rows], self.clock()):     # GB-050
            for r in rows:
                a = analyse_item(self.repo, self.h, market_id, r["item_key"], self.clock(), r["name"])
                # "if you bought 20 right now": only from a live scan, never from a days-old one (TAB-APPA-004)
                d20 = depth_costs(current_listings(self.repo, market_id, r["item_key"], a.observed_at), (20,)) \
                    if a.observed_at and a.live else {}
                out.append({"item_key": r["item_key"], "name": r["name"], "quality": r["quality"],
                            "buy20_avg": (d20.get("20") or {}).get("avg"),
                            "current": a.market_value, "live": a.live, "observed_at": a.observed_at,
                            "avg_30d": a.hist_avg_30d, "trend_7d": a.trends["7d"], "units": a.units,
                            "days_of_history": a.days_of_history,
                            "demand_per_day": a.demand.get("units_per_day"), **_xs_keys(a.demand),
                            "deviation": a.deviation_from_avg,
                            "confidence": a.confidence, "flags": [f.code for f in a.flags],
                            "profit_potential": _potential(a), "last_rollup_day": r["day"], "today": today})
        return out

    def weekday_profile(self, market_id: str, item_key: str | None = None, days: int = 90) -> dict:
        """Best days: average price per weekday relative to the item's average over the period
        (from daily market values). For the whole market, the median across the most-listed items.
        Needs at least 2 weeks of history to say anything."""
        today = epoch_day(self.clock())
        if item_key:
            rows = self.repo.query("SELECT day, market_value v FROM price_daily WHERE market_id=? AND item_key=? "
                                   "AND day>=? AND market_value IS NOT NULL", (market_id, item_key, today - days))
            series = {item_key: rows}
        else:
            keys = [r["item_key"] for r in self.repo.query(
                """SELECT item_key FROM price_daily WHERE market_id=? AND day>=? GROUP BY item_key
                   HAVING COUNT(*)>=14 ORDER BY SUM(units_listed) DESC LIMIT 200""", (market_id, today - days))]
            series = {k: self.repo.query("SELECT day, market_value v FROM price_daily WHERE market_id=? AND item_key=? "
                                         "AND day>=? AND market_value IS NOT NULL", (market_id, k, today - days))
                      for k in keys}
        per_day: dict[int, list[float]] = {i: [] for i in range(7)}
        n_days = 0
        for rows in series.values():
            if len(rows) < 14:
                continue
            avg = sum(r["v"] for r in rows) / len(rows)
            by: dict[int, list[float]] = {i: [] for i in range(7)}
            for r in rows:
                by[(r["day"] + 3) % 7].append(r["v"] / avg)      # epoch day 0 was a Thursday -> 0 = Monday
            for i in range(7):
                if by[i]:
                    per_day[i].append(sum(by[i]) / len(by[i]))
            n_days = max(n_days, len(rows))
        if not any(per_day.values()):
            return {"available": False, "note": "needs at least 14 days of price history"}
        def med(xs):
            xs = sorted(xs)
            return xs[len(xs) // 2] if xs else None
        idx = [round(med(per_day[i]) - 1, 4) if per_day[i] else None for i in range(7)]
        valid = [(v, i) for i, v in enumerate(idx) if v is not None]
        return {"available": True, "relative": idx, "cheapest_day": min(valid)[1], "dearest_day": max(valid)[1],
                "items": sum(1 for r in series.values() if len(r) >= 14), "days": n_days,
                "labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}

    def sales(self, days: int = 30, item_id: int | None = None) -> dict:
        """Your auction sales, purchases and expiries from the mail the addon read (0.7.0+)."""
        since = self.clock() - days * DAY_MS
        where, args = "occurred_at>=?", [since]
        if item_id is not None:
            where += " AND item_id=?"
            args.append(item_id)
        items = self.repo.query(f"""
            SELECT item_id, MAX(item_name) name,
                   SUM(CASE WHEN kind='sale' THEN quantity ELSE 0 END) sold,
                   SUM(CASE WHEN kind='sale' THEN gross ELSE 0 END) gross,
                   SUM(CASE WHEN kind='sale' THEN cut ELSE 0 END) cut,
                   SUM(CASE WHEN kind='sale' THEN net ELSE 0 END) net,
                   SUM(CASE WHEN kind='sale' THEN 1 ELSE 0 END) sales,
                   SUM(CASE WHEN kind='expired' THEN quantity ELSE 0 END) expired,
                   SUM(CASE WHEN kind='cancelled' THEN quantity ELSE 0 END) cancelled,
                   SUM(CASE WHEN kind='purchase' THEN quantity ELSE 0 END) bought,
                   SUM(CASE WHEN kind='purchase' THEN gross ELSE 0 END) paid,
                   MAX(CASE WHEN kind='sale' THEN occurred_at END) last_sale
            FROM auction_mail WHERE {where} GROUP BY COALESCE(item_id, item_name) ORDER BY net DESC""", tuple(args))
        for r in items:
            r["avg_unit"] = round(r["gross"] / r["sold"]) if r["sold"] else None
            listed = (r["sold"] or 0) + (r["expired"] or 0)
            r["sell_through"] = round(r["sold"] / listed, 3) if listed else None
        tot = {k: sum((r[k] or 0) for r in items) for k in ("sold", "gross", "cut", "net", "sales", "expired", "bought", "paid")}
        listed = tot["sold"] + tot["expired"]
        tot["sell_through"] = round(tot["sold"] / listed, 3) if listed else None
        recent = self.repo.query(
            f"SELECT m.*, c.name AS character FROM auction_mail m LEFT JOIN character c USING (character_id) "
            f"WHERE {where.replace('occurred_at', 'm.occurred_at').replace('item_id', 'm.item_id')} "
            "ORDER BY m.occurred_at DESC LIMIT 100", tuple(args))
        return {"days": days, "totals": tot, "items": items, "recent": recent,
                "note": "From your auction mail (addon 0.7.0+), recorded when you open the mailbox. Sell-through = sold / (sold + expired)."}

    # ── quick lookups ───────────────────────────────────────────────────────
    def item_names(self, q: str, market_id: str | None = None, limit: int = 12) -> list[dict]:
        """Autocomplete: items whose name contains q (or the id), ones priced at this house first."""
        q = (q or "").strip()[:100]
        # an id only for ASCII digits that fit an item id: '²' passed isdigit() and int() raised, 30 digits
        # overflowed the SQLite bind (SVC-006 / GB-114)
        qid = int(q) if q.isascii() and q.isdigit() and len(q) <= 10 else -1
        if len(q) < 2 and qid < 0:
            return []
        rows = self.repo.query(
            """SELECT i.item_id, i.name, i.quality,
                      EXISTS(SELECT 1 FROM price_daily p WHERE p.market_id=? AND p.item_key=CAST(i.item_id AS TEXT)) priced
               FROM item i WHERE i.name LIKE ? OR i.item_id=?
               ORDER BY priced DESC, (i.name LIKE ?) DESC, length(i.name) LIMIT ?""",
            (market_id or "", f"%{q}%", qid, f"{q}%", int(limit)))
        out = [{"item_id": r["item_id"], "name": r["name"], "quality": r["quality"], "priced": bool(r["priced"])} for r in rows]
        if len(out) < limit:
            # Forever's own item data (recipe database download) knows items no scan or addon has named yet
            have = {r["item_id"] for r in out}
            for r in self.repo.query(
                    """SELECT c.item_id, c.name, c.quality,
                              EXISTS(SELECT 1 FROM price_daily p WHERE p.market_id=? AND p.item_key=CAST(c.item_id AS TEXT)) priced
                       FROM catalog_item c WHERE (c.name LIKE ? OR c.item_id=?) AND c.name IS NOT NULL
                       ORDER BY priced DESC, (c.name LIKE ?) DESC, length(c.name) LIMIT ?""",
                    (market_id or "", f"%{q}%", qid, f"{q}%", int(limit))):
                if r["item_id"] not in have and len(out) < limit:
                    out.append({"item_id": r["item_id"], "name": r["name"], "quality": r["quality"], "priced": bool(r["priced"])})
        return out

    def item_houses(self, market_id: str, item_key: str) -> list[dict]:
        """The item at every house you have prices for, and what buying it here and selling there makes
        per unit after that house's cut (buy at the cheapest listing here; sell at its usual price there)."""
        today = epoch_day(self.clock())
        mids = [r["market_id"] for r in self.repo.query(
            "SELECT DISTINCT p.market_id FROM price_daily p JOIN market m USING (market_id) WHERE p.item_key=? "
            "AND p.day>=? AND m.provisional=0", (item_key, today - 14))]
        here_m = self.repo.get_market(market_id)

        def same_realm(m: str) -> bool:     # items can't move between realms: only those houses are flips
            o = self.repo.get_market(m)
            if not here_m or not o:
                return False
            return (getattr(o, "region", None), getattr(o, "ruleset", None), getattr(o, "realm", None)) == \
                (getattr(here_m, "region", None), getattr(here_m, "ruleset", None), getattr(here_m, "realm", None))
        here = analyse_item(self.repo, self.h, market_id, item_key, self.clock())
        buy = here.current_min if here.live else None
        out = []
        for m in mids:
            a = analyse_item(self.repo, self.h, m, item_key, self.clock())
            cut = cut_rate(self.house_type(m))
            # the sell anchor: the 30-day median only on MIN_MEDIAN_DAYS+ days in its window (GB-001)
            med_ok = a.hist_median_30d if a.days_of_history >= MIN_MEDIAN_DAYS else None
            sell = med_ok or (a.market_value if a.live else None)
            # never above the other house's current lowest listing: the same rule as Neutral ⇄ Faction
            # (TAB-APPB-016); the median leg is then the live price's
            if med_ok and a.live and a.current_min and a.current_min < med_ok:
                sell, med_ok = a.current_min, None
            row = {"market_id": m, "house_type": self.house_type(m), "here": m == market_id,
                   "market_value": a.market_value if a.live else None, "median_30d": a.hist_median_30d,
                   "current_min": a.current_min if a.live else None, "units": a.units if a.live else None,
                   "demand_per_day": a.demand.get("units_per_day"), **_xs_keys(a.demand),
                   "observed_at": a.observed_at, "cut_rate": cut}
            row["same_realm"] = m == market_id or same_realm(m)
            tm = TrustModel(self.repo, self.h, m, self.clock())     # trust fields of the row (P3-03)
            tm._a[str(item_key)] = a
            if m != market_id and buy and sell and row["same_realm"]:
                net = sell * (1 - cut)
                row["flip_profit"] = round(net - buy)
                row["flip_roi"] = round((net - buy) / buy, 4)
                th = TrustModel(self.repo, self.h, market_id, self.clock())
                th._a[str(item_key)] = here
                legs = [th.buy_price(item_key, allow_stale=False),
                        tm.median_price(item_key, side="sell") if med_ok else tm.sell_price(item_key)]
                t = combine_quotes(legs)
                t.pop("observed_at", None)
                row.update(t)
            else:
                row.update(tm.sell_price(item_key).fields())
            out.append(row)
        return sorted(out, key=lambda r: (not r["here"], -(r.get("flip_profit") or -10**12)))

    # ── forecasts / swing trades ────────────────────────────────────────────
    def price_forecast(self, market_id: str, item_key: str, horizon: int = 7, check_h: int = 3,
                       history_days: int = 60) -> dict | None:
        """Kalman-filter forecast of the daily market value (market/forecast.py), with its backtest."""
        from ..market import forecast as fc
        today = epoch_day(self.clock())
        rows = self.repo.price_daily(market_id, item_key, today - history_days + 1, today)
        ys, ws, _ = fc.series(rows, today - history_days + 1, today)
        f = fc.forecast(ys, ws, horizon, check_h)
        if f:
            f["from_day"] = today
        return f

    def unit_price(self, market_id: str, item_id: int, _cache: dict | None = None) -> int | None:
        """What a material you GET (disenchanting) is worth: the trust model's sell price (market/quote.py):
        market value now if live, outlier-guarded; else the lower of the median and the last price seen.
        Never a buy price: what to pay for something is `buy_quote` (GI-003)."""
        if _cache is not None and item_id in _cache:
            return _cache[item_id]
        v = self.sell_quote(market_id, item_id).value
        if _cache is not None:
            _cache[item_id] = v
        return v

    def sell_quote(self, market_id: str, item_id, now: int | None = None):
        """The shared sell-side PriceQuote of one item (market/quote.py)."""
        return TrustModel(self.repo, self.h, market_id, now if now is not None else self.clock()).sell_price(item_id)

    def _shared_sales(self, market_id: str, item_key: str) -> dict | None:
        """Pooled sales of Gold Intel users who share theirs (sources/shared_sales.py), or None."""
        try:
            from ..sources.shared_sales import item_sales
            return item_sales(self.repo, market_id, item_key, self.clock())
        except Exception:  # noqa: BLE001 - a database without the table yet (before migration 13)
            return None

    def _pooled_scan(self, market_id: str, item_key: str, newest_own: int | None) -> dict | None:
        """Other players' gap scan of this item, when newer than your data (sources/shared_sales.py), or None."""
        try:
            from ..sources.shared_sales import item_scan
            return item_scan(self.repo, market_id, item_key, newest_own, self.clock())
        except Exception:  # noqa: BLE001 - a database without the table yet (before migration 16)
            return None

    def _post_price(self, market_id: str, item_key: str, a, held: int) -> dict | None:
        """The price to post at for the most gold per day (market/selling.best_post_price), for what you hold here
        (at least 1), at the low end of the sales rate and your measured share of sales."""
        try:
            from ..fees import cut_rate
            from ..market.demand import share as demand_share
            from ..market.selling import best_post_price
            if not a.observed_at or not a.live:
                return None
            rate = (a.demand or {}).get("sizing_per_day") or (a.demand or {}).get("units_per_day")
            ls = current_listings(self.repo, market_id, item_key, a.observed_at)
            iid, _ = split_item_key(item_key)
            cost, cost_source = self._post_cost(iid, held)
            # undercut=None on purpose: the undercut model (market/selling.undercut_rate, EC-04) is opt-in and not
            # yet validated against real days to sell; the card keeps the fixed-queue days and its caveat says so.
            units = max(1, int(held or 0))
            # 0.25.0: each candidate price is ranked after its OWN expected deposit cost (its units ahead change
            # its chance to sell per listing); one DepositRisk serves every candidate and the deposit card.
            dr = None
            try:
                from ._common import _deposit_risk
                dr = _deposit_risk(self.repo, self.clock())
            except Exception as exc:  # noqa: BLE001 - no deposit model: ranked before the deposit, said
                log.warning("post price: deposit model unavailable: %s", exc)
            dcost = (lambda ahead: dr.assess(market_id, int(iid), units, a.demand, int(ahead))) if dr else None
            out = best_post_price(ls, units, rate, cut_rate(self.house_type(market_id)),
                                  cost=cost, market_value=a.hist_median_30d or a.market_value,
                                  share=demand_share(a.demand), share_basis=(a.demand or {}).get("share_basis"),
                                  undercut=None, deposit_cost=dcost)
            if out:
                out["units"] = units
                out["cost_source"] = cost_source
                out["timing"] = self._post_timing(market_id, item_key)
                out["deposit"] = self._post_deposit(market_id, iid, out["units"], a.demand, out.get("best"), dr=dr)
            return out
        except Exception:  # noqa: BLE001 - an extra card; the page goes without it
            return None

    def _post_deposit(self, market_id: str, item_id: int, units: int, demand: dict | None, best: dict | None,
                      dr=None) -> dict:
        """The deposit for posting `units` at the posting rules' listing length (0.24.1), and the expected deposit
        cost the best price carries. best_post_price leaves the deposit out entirely (its profit is (price x (1 - cut)
        - cost) x units), so nothing is counted twice. The deposit itself comes back on a sale: what a post costs is
        the deposit lost on each expiry before the sale, the same expected deposit cost (market/expiry.DepositRisk:
        learned in game > your sale mail > the reported formula only where it fits your own deposits) that Flips,
        Crafting and the Desk take off their profit. It is subtracted from the best price's profit / revenue in new
        keys (`profit_after_deposit`, `revenue_after_deposit` and their `..._per_day_after_deposit`); `profit`, `revenue`
        and every candidate stay before it.
        0.25.0: best_post_price now sets those keys itself on EVERY candidate (each with its own expected deposit
        cost) and ranks on them; when `best` already carries them they are left as they are (never subtracted twice)
        and `expected_cost` here is the same assess for the best price's units ahead, so the card and the best row
        agree. Called without them (deposit ranking fell back, or called alone) it subtracts for the best price
        only, as in 0.24.1.
        -> {"amount" (copper or None), "basis": "learned" | "mail" | "estimate" | None, "label", "duration",
            "expected_cost" (None when not estimable, never 0 for unknown), "expected_cost_basis", ...}"""
        basis_of = {"learned": "learned", "mail": "mail", "estimated": "estimate"}
        try:
            from ._common import _deposit_risk
            ahead = int((best or {}).get("units_ahead") or 0)
            r = (dr or _deposit_risk(self.repo, self.clock())).assess(market_id, int(item_id), int(units), demand,
                                                                      ahead)
        except Exception as exc:  # noqa: BLE001 - the deposit is an extra line: unknown, said
            log.warning("post price: deposit unreadable: %s", exc)
            return {"amount": None, "basis": None, "label": "deposit could not be read", "expected_cost": None,
                    "expected_cost_basis": None, "duration": None}
        dep = r.get("deposit")
        out = {"amount": dep, "basis": basis_of.get(r.get("deposit_source")) if dep is not None else None,
               "label": r.get("deposit_basis"), "duration": r.get("duration"),
               "refunded_on_sale": True, "refund_basis": "assumed (classic behaviour; unverified for Forever)",
               "expected_cost": r["cost"] if r.get("known") else None, "expected_cost_basis": r.get("basis"),
               "expiries": r.get("expiries"), "p_sell": r.get("p"), "p_basis": r.get("p_basis"),
               "max_expires": r.get("max_expires"), "estimate": True}
        if r.get("deposit_estimated"):
            out["fit"] = r.get("deposit_fit")
        if best and out["expected_cost"] is not None and best.get("deposit_expected_cost") is not None:
            # ranked after the deposit (best_post_price): the keys are already there, for this same cost
            out["note"] = ("each price was ranked after its own expected deposit cost (more units listed below a "
                           "price means more expiries before it sells)")
        elif best and out["expected_cost"] is not None:
            c = int(out["expected_cost"])
            days = max(float(best.get("days") or 0), 0.25)          # the same floor as best_post_price's per day
            if best.get("profit") is not None:
                best["profit_after_deposit"] = best["profit"] - c
                best["per_day_after_deposit"] = round(best["profit_after_deposit"] / days)
            if best.get("revenue") is not None:
                best["revenue_after_deposit"] = best["revenue"] - c
                best["revenue_per_day_after_deposit"] = round(best["revenue_after_deposit"] / days)
            out["note"] = "the price was chosen before the deposit; the expected deposit cost is then taken off it"
        return out

    def _post_cost(self, item_id: int, held: int) -> tuple[int | None, str | None]:
        """What one unit cost you, for the post-price card's profit (EC-02): the open lots you still hold from the
        Flip / Crafting tracker (posting.cost_basis) when you hold some here, else the cost you entered in Settings
        (user_costs), else unknown (None: the card shows revenue, never revenue as profit)."""
        if held and held > 0:
            try:
                from ..posting import cost_basis
                cb = cost_basis(self).get(int(item_id))
                if cb and cb.get("cost") is not None:
                    # whole copper, rounded UP: a profit is never overstated by the rounding
                    return math.ceil(float(cb["cost"])), f"held_{cb.get('source') or 'lots'}"
            except Exception as exc:  # noqa: BLE001 - no tracker data: fall back to the entered cost
                log.warning("post price: cost basis unreadable: %s", exc)
        costs = self.repo.get_setting("user_costs", {}) or {}
        v = costs.get(str(item_id), costs.get(item_id)) if isinstance(costs, dict) else None
        if v is not None:
            try:
                return math.ceil(float(v)), "user_costs"
            except (TypeError, ValueError):
                return None, None
        return None, None

    def _post_timing(self, market_id: str, item_key: str) -> dict | None:
        """When to post (market/hours.py): the hour its price runs highest and the hour most of it sells, when the
        item's hourly pattern is reliable; "now" when the best hour is within the next 2 hours."""
        try:
            from ..market.hours import item_profile
            p = item_profile(self.repo, market_id, item_key, self.clock())
        except Exception:  # noqa: BLE001
            return None
        if not p.get("available"):
            return None
        b = p.get("best") or {}
        sell, busy = b.get("sell"), b.get("busiest")
        if not sell and not busy:
            return None
        import datetime as _dt
        from ..market.hours import tz_from
        tz, label = tz_from(None, None)
        hour_now = _dt.datetime.fromtimestamp(self.clock() / 1000, tz).hour
        pick = sell or busy or {}
        target = int(pick.get("hour") or 0)
        wait = (target - hour_now) % 24
        return {"sell_hour": sell and sell["hour"], "sell_rel": sell and sell["rel"], "busiest_hour": busy and busy["hour"],
                "tz": label, "hours_to_wait": wait, "advice": "now" if wait <= 2 or wait >= 22 else f"in about {wait} h"}

    def _sell_ratio(self, market_id: str, item_key: str) -> dict | None:
        try:
            from ..market.selling import sell_ratios
            return sell_ratios(self.repo, market_id, [item_key], self.clock()).get(item_key)
        except Exception:  # noqa: BLE001
            return None

    def item_detail(self, market_id: str, item_key: str, days: int = 60) -> dict:
        now = self.clock()
        iid, variant = split_item_key(item_key)
        meta = self.item_meta(iid)
        a = analyse_item(self.repo, self.h, market_id, item_key, now, meta.get("name"))
        hist = self.repo.price_daily(market_id, item_key, epoch_day(now) - days, epoch_day(now))
        listings = []
        if a.observed_at:
            listings = sorted(({"unit": l.unit, "quantity": l.quantity, "listings": l.listings}
                               for l in current_listings(self.repo, market_id, item_key, a.observed_at)),
                              key=lambda x: x["unit"])[:200]
        obs = self.repo.query(
            """SELECT observed_at, source, COUNT(*) rows, SUM(quantity) units, MIN(unit_buyout) min_unit
               FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=?
               GROUP BY observed_at, source ORDER BY observed_at DESC LIMIT 100""",
            (market_id, item_key, now - days * DAY_MS))
        here = self.characters_at(market_id)          # what you hold where you can sell it (GB-176)
        held = sum(r["quantity"] for r in self.repo.query(          # newest snapshot of each place: linear (GB-019)
            """SELECT s.character_id, s.quantity FROM inventory_snapshot s
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                     GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
               WHERE s.item_id=?""", (iid,)) if int(r["character_id"]) in here)
        sig = signal_for(a, held_units=held)
        depth = depth_costs(current_listings(self.repo, market_id, item_key, a.observed_at)) if a.observed_at else None
        your_sales = self.sales(30, item_id=iid)["items"]
        de = self.disenchant_value(market_id, iid)
        try:
            fcast = self.price_forecast(market_id, item_key)
        except Exception:  # noqa: BLE001 - a forecast must never break the item page
            fcast = None
        try:
            houses = self.item_houses(market_id, item_key)
        except Exception:  # noqa: BLE001
            houses = []
        tm = TrustModel(self.repo, self.h, market_id, now)          # the shared quotes (P3-03): what buying /
        tm._a[str(item_key)] = a                                     # selling it costs / fetches, with trust
        bq, sq = tm.buy_price(item_key), tm.sell_price(item_key)
        out = {"forecast": fcast, "houses": houses, "analysis": a.to_dict(), "meta": meta, "variant": variant, "history": hist, "disenchant": de,
                "disenchant_note": None if de else self.disenchant_none_reason(iid),
                "buy_quote": bq.to_dict(), "sell_quote": sq.to_dict(),
                "your_sales": your_sales[0] if your_sales else None,
                "shared_sales": self._shared_sales(market_id, item_key),
                "pooled_scan": self._pooled_scan(market_id, item_key, a.observed_at),
                "post_price": self._post_price(market_id, item_key, a, held),
                "sell_ratio": self._sell_ratio(market_id, item_key),
                "listings": listings, "snapshots": obs, "held_units": held, "signal": sig.__dict__, "depth": depth,
                "weekdays": self.weekday_profile(market_id, item_key)}
        # third-party sales figures shaped a rate shown here (the "At every house" rows, the item's own estimate):
        # the provider credits once at the top level (0.26.0 review H5); no key at all otherwise
        from ..market.demand import add_credits
        return add_credits(out, houses, [_xs_keys(a.demand)])

    def cleared(self, market_id: str, item_key: str, days: int = 7) -> dict | None:
        """What actually left the AH, between Blizzard snapshots up to 12 h apart, counted by the same
        removal classifier as demand (market/lifecycle.classify_pair, with the weights measured on your
        own auctions; ENG-018): units bought out of stacks (certain), early removals weighted by how
        likely they were sales (cancels excluded), ambiguous ones by the chance they went before
        expiring, and listings posted and bought between two snapshots.
        {units (expected sales), certain_units, per_day, sold_unit (the price they sold around:
        sold value / expected units, as demand's cleared_price), pairs, span_days} or None without
        Blizzard snapshot pairs."""
        now = self.clock()
        since = now - days * DAY_MS
        rows = self.repo.query(
            """SELECT o.observed_at, o.auction_ref, o.quantity, o.unit_buyout, o.time_left, b.scope
               FROM auction_observation o JOIN ingest_batch b USING (batch_id)
               WHERE o.market_id=? AND o.item_key=? AND o.source='blizzard_api' AND o.observed_at>=?
               ORDER BY o.observed_at, o.obs_id""",
            (market_id, item_key, since))
        return self._cleared_from(market_id, item_key, [(r["observed_at"], r["auction_ref"], r["quantity"],
                                                         r["unit_buyout"], r["time_left"], r["scope"]) for r in rows],
                                  since, {})

    CLEARED_CHUNK = 16       # items per statement in cleared_many: 7 days of their Blizzard rows, fetched whole

    def cleared_many(self, market_id: str, item_keys: list[str], days: int = 7) -> dict[str, dict | None]:
        """cleared() for many items of a house: their Blizzard rows CLEARED_CHUNK items per statement (each fetched
        whole, so no read stays open while the pairs are classified) and the snapshot times once per scope. The same
        rows in the same order per item (observed_at, then obs_id) and the same numbers as one cleared() each."""
        now = self.clock()
        since = now - days * DAY_MS
        out: dict[str, dict | None] = {}
        times_memo: dict = {}
        keys = list(dict.fromkeys(str(k) for k in item_keys))
        for i in range(0, len(keys), self.CLEARED_CHUNK):
            ch = keys[i:i + self.CLEARED_CHUNK]
            per: dict[str, list] = {k: [] for k in ch}
            cur = self.repo.conn.cursor()
            cur.row_factory = None
            for k, *row in cur.execute(
                    f"""SELECT o.item_key, o.observed_at, o.auction_ref, o.quantity, o.unit_buyout, o.time_left, b.scope
                        FROM auction_observation o JOIN ingest_batch b USING (batch_id)
                        WHERE o.market_id=? AND o.item_key IN ({','.join('?' * len(ch))}) AND o.source='blizzard_api'
                          AND o.observed_at>=? ORDER BY o.item_key, o.observed_at, o.obs_id""",
                    (market_id, *ch, since)).fetchall():
                per[k].append(tuple(row))
            for k in ch:
                out[k] = self._cleared_from(market_id, k, per[k], since, times_memo)
        return out

    def _cleared_from(self, market_id: str, item_key: str, rows: list[tuple], since: int, times_memo: dict) -> dict | None:
        """cleared() from the item's rows (observed_at, auction_ref, quantity, unit_buyout, time_left, scope)."""
        from ..market.demand import _weights
        from ..market.lifecycle import FIELDS, MAX_GAP_MS, classify_pair
        if not rows:
            return None
        scope = rows[-1][5]
        snaps: dict[int, dict] = {}
        for at, ref, q, unit, tl, _sc in rows:
            snaps.setdefault(at, {})[ref] = (item_key, q, unit, tl)
        times = times_memo.get(scope)
        if times is None:
            times = times_memo[scope] = [t["observed_at"] for t in self.repo.query(
                "SELECT observed_at FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND complete=1 "
                "AND status='ok' AND scope=? AND observed_at>=? ORDER BY observed_at", (market_id, scope, since))]
        w_near, w_high = _weights(self.repo)
        i_est, i_part, i_val = FIELDS.index("sales_est"), FIELDS.index("partial"), FIELDS.index("sold_value")
        est = certain = value = 0.0
        pairs, span_ms = 0, 0
        for a, b in zip(times, times[1:]):
            g = b - a
            if g <= 0 or g > MAX_GAP_MS:
                continue
            pairs += 1
            span_ms += g
            row = classify_pair(snaps.get(a, {}), snaps.get(b, {}), g, scope == "commodities",
                                w_near=w_near, w_high=w_high).get(item_key)
            if row:
                est += row[i_est]
                certain += row[i_part]
                value += row[i_val]
        if not pairs:
            return None
        span = span_ms / DAY_MS or 1
        out = {"units": round(est, 2), "certain_units": certain, "per_day": round(est / span, 2), "pairs": pairs,
               "span_days": round(span, 2)}
        if est > 0:
            out["sold_unit"] = round(value / est)
        return out

    def cheapest_listing_age_h(self, market_id: str, item_key: str, at: int) -> float | None:
        """How long the cheapest listing in the latest snapshot has been up unsold (by auction id)."""
        return self.cheapest_listing_ages_h(market_id, {item_key: at})[item_key]

    def cheapest_listing_ages_h(self, market_id: str, at_by_key: dict[str, int | None],
                                chunk: int = 400) -> dict[str, float | None]:
        """cheapest_listing_age_h for many items at once: two statements per 400 items, not two per item (a whole-house
        build such as vendor_flips must not ask the index once per item). Among equal cheapest prices the oldest listing wins (owner decision 2026-12-17)."""
        out: dict[str, float | None] = {k: None for k in at_by_key}
        items = [(k, at) for k, at in at_by_key.items() if at is not None]     # no time: None, as before
        for i in range(0, len(items), chunk):
            ch = items[i:i + chunk]
            vals = ",".join("(?,?)" for _ in ch)
            flat = [x for kv in ch for x in (kv[0], int(kv[1]))]
            refs = self.repo.query(
                "SELECT v.column1 k, v.column2 t, (SELECT o.auction_ref FROM auction_observation o WHERE o.market_id=? "
                "AND o.item_key=v.column1 AND o.observed_at=v.column2 AND o.auction_ref IS NOT NULL AND o.auction_ref<>'' "
                "AND o.unit_buyout=(SELECT MIN(m.unit_buyout) FROM auction_observation m WHERE m.market_id=? "
                "AND m.item_key=v.column1 AND m.observed_at=v.column2) "
                # oldest listing wins a price tie (earliest first sighting), then obs_id: owner decision 2026-12-17
                "ORDER BY (SELECT MIN(f.observed_at) FROM auction_observation f WHERE f.market_id=? "
                "AND f.item_key=o.item_key AND f.auction_ref=o.auction_ref), o.obs_id LIMIT 1) ref "
                f"FROM (VALUES {vals}) v", (market_id, market_id, market_id, *flat))
            found = [(r["k"], r["t"], r["ref"]) for r in refs if r["ref"]]
            if not found:
                continue
            vals = ",".join("(?,?)" for _ in found)
            firsts = self.repo.query(
                "SELECT v.column1 k, (SELECT MIN(o.observed_at) FROM auction_observation o WHERE o.market_id=? "
                f"AND o.item_key=v.column1 AND o.auction_ref=v.column2) t FROM (VALUES {vals}) v",
                (market_id, *[x for f in found for x in (f[0], f[2])]))
            first = {r["k"]: r["t"] for r in firsts}
            for k, t, _ in found:
                if first.get(k):
                    out[k] = round((t - first[k]) / 3_600_000, 1)
        return out

    def item_sales(self, market_id: str, item_key: str, days: int = 30) -> dict:
        from ..market.calibration import item_sales
        return item_sales(self.repo, market_id, item_key, self.clock(), days)


def _xs_keys(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)

"""Services: flipping, swing, shuffles, vendor flips, disenchanting, capital and the scorecard (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

import re
from typing import cast

from ..config import FEES   # the one fee model (config.py); services.FEES stays importable
from ..fees import cut_rate
from ..flipping.engine import STRATEGIES, CapitalRules, allocate, evaluate_flip, signal_for
from ..market.analysis import analyse_item, current_listings
from ..market.history import DAY_MS, epoch_day
from ..market.quote import TrustModel, combine as combine_quotes
from ..models import exact_unit, split_item_key

from ._common import (AH_TO_VENDOR_MIN_C, AH_TO_VENDOR_MIN_ROI, DEPOSIT_NOTE, ServicesPart, _ah_deposit, _copy_trust, _trust_rows, shared)



# One line per kind of reason in "Why items were skipped": each item's own numbers (its price, volatility,
# confidence, demand) made every item its own reason, so the top 6 were six prices (TAB-APPB-004).
_REASON_GROUPS = (
    (re.compile(r"^no listings at or below .*"), "no listings at or below the buy price"),
    (re.compile(r"^volatility \d[\d.]* > .*"), "volatility above the strategy's limit"),
    (re.compile(r"^confidence [\d.]+ < [\d.]+(.*)$"), r"confidence below the strategy's minimum\1"),
    (re.compile(r"^needs (\d+)\+ days of history.*"), r"needs \1+ days of history"),
    (re.compile(r"^demand too low to sell within ([\d.]+) days.*"), r"demand too low to sell within \1 days"),
)


def reason_group(why: str) -> str:
    w = re.sub(r"\s*\((have|cheapest)[^)]*\)", "", why)
    for rx, repl in _REASON_GROUPS:
        if rx.match(w):
            return rx.sub(repl, w)
    return w

BUSIEST_DAYS_PER_READ = 6        # busiest_keys: days of daily rows per statement (each fetched whole)


def busiest_keys(repo, market_id: str, since: int, today: int, n: int, only_items: bool) -> list[str]:
    """The house's item keys by their most units listed on any day since `since` (own daily rows and auctionhouse.fyi
    days), most first, ties by item key; the first `n` (n < 0: all). The answer of the one statement

        SELECT item_key, MAX(u) u FROM (SELECT item_key, units_listed u FROM price_daily WHERE market_id=? AND day>=?
          UNION ALL SELECT item_key, quantity u FROM external_daily WHERE market_id=? AND day>=?)
        GROUP BY item_key ORDER BY u DESC, item_key LIMIT ?

    read BUSIEST_DAYS_PER_READ days per statement and merged here (perf pass 3: the one statement held a read for
    ~0.5 s on a 127k-key house, keeping the WAL from being checkpointed meanwhile). MAX ignores NULL; NULL sorts last
    under DESC, ties by key in byte order (Python's str order for UTF-8 text)."""
    where = "AND instr(item_key,'|')=0" if only_items else ""
    best: dict[str, object] = {}

    def merge(rows) -> None:
        for k, u in rows:
            if k not in best:
                best[k] = u
            elif u is not None and (best[k] is None or u > best[k]):  # type: ignore[operator]
                best[k] = u
    last = max(today, since)
    for d in range(since, last + 1, BUSIEST_DAYS_PER_READ):        # price_daily along its (market_id, day) index
        hi = d + BUSIEST_DAYS_PER_READ - 1 if d + BUSIEST_DAYS_PER_READ <= last else None   # the last chunk: no bound
        merge(repo.conn.execute(
            f"SELECT item_key, MAX(units_listed) FROM price_daily WHERE market_id=? AND day>=? "
            f"{'AND day<=?' if hi is not None else ''} {where} GROUP BY item_key",
            (market_id, d, hi) if hi is not None else (market_id, d)).fetchall())
    # auctionhouse.fyi days in one statement (its key starts with the source: a day range would rescan it)
    merge(repo.conn.execute(f"SELECT item_key, MAX(quantity) FROM external_daily WHERE market_id=? AND day>=? {where} "
                            f"GROUP BY item_key", (market_id, since)).fetchall())
    order = sorted(best.items(), key=lambda kv: (1, 0, kv[0]) if kv[1] is None else (0, -kv[1], kv[0]))  # type: ignore[operator]
    keys = [k for k, _u in order]
    return keys if n < 0 else keys[:n]


class FlipsMixin(ServicesPart):
    @shared                                   # perf (2026-12): Opportunities, the advisor and the Swing page share it
    def swing(self, market_id: str, horizon: int = 3, limit: int = 150, min_prob: float = 0.6,
              min_roi: float = 0.10) -> dict:
        """Buy now, sell in `horizon` days: items whose forecast (and its backtest) say the price should
        recover enough to pay the AH cut. Estimates, never guarantees: every row carries its backtest.

        Every gate is counted: `funnel` (items left after each gate, in order), `skipped` (why items
        dropped out), `near_misses` (the items that got furthest, with the gate they failed and its
        numbers) and `history` (days of daily prices this house has vs the days a trade needs, and the
        day the first results can be expected), so an empty page says why instead of looking broken."""
        import math
        from collections import Counter
        from ..market import forecast as fc
        from ..market.demand import share as _share, sizing as _sz
        from ..market.expiry import DepositRisk
        horizon = max(1, min(7, int(horizon)))
        now = self.clock()
        today = epoch_day(now)
        cut = cut_rate(self.house_type(market_id))
        need = fc.MIN_HISTORY_DAYS
        priced = self.repo.query(
            "SELECT item_key, AVG(units_listed) u, COUNT(*) n FROM price_daily WHERE market_id=? AND day>=? "
            "AND instr(item_key,'|')=0 GROUP BY item_key", (market_id, today - 30))
        enough = sorted((r for r in priced if r["n"] >= fc.MIN_OBS), key=lambda r: -(r["u"] or 0))
        keys = [r["item_key"] for r in enough[:limit]]
        names = self.names(keys)
        n_days = {r["item_key"]: r["n"] for r in enough}

        def f_days(k: str) -> int:
            return int(n_days.get(k) or 0)
        opps: list[dict] = []
        skipped: Counter = Counter()
        skills = []
        reached: dict[str, int] = {}                 # gate index -> items that passed it
        misses: list[tuple] = []                     # (gates passed, closeness, row)
        risk = DepositRisk(self.repo, now, FEES)       # the AH leg's expected deposit loss (GB-174, decision 6)
        gates = [f"{need}+ days of prices", "forecast checked on 5+ days",
                 "forecast beat 'price stays the same'", "current price", "sales estimate of 1+/day",
                 "listed below the buy price", f"{min_prob:.0%}+ chance of a profit",
                 f"{min_roi:.0%}+ return after deposit risk"]

        def drop(k: str, passed: int, reason: str, closeness: float, **info) -> None:
            skipped[reason] += 1
            misses.append((passed, closeness, {"item_key": k, "name": names.get(k), "failed": gates[passed],
                                               "reason": reason, **info}))

        def ok(g: int) -> None:
            reached[gates[g]] = reached.get(gates[g], 0) + 1

        for k in keys:
            f = self.price_forecast(market_id, k, horizon, horizon)
            if not f:                               # under 10 days inside the 60-day window
                drop(k, 0, f"fewer than {need} days of prices", 0.0, days=f_days(k))
                continue
            days = f["observed_days"]
            if days < need:
                drop(k, 0, f"fewer than {need} days of prices", days / need, days=days)
                continue
            ok(0)
            bt = f["backtest"]
            if not bt or bt["points"] < fc.MIN_POINTS:
                drop(k, 1, "too few recent days to check the forecast on", 0.0, days=days)
                continue
            ok(1)
            if bt["skill"] is not None:
                skills.append((bt["skill"], bt["points"], bt["coverage80"]))
            if bt["skill"] is None or bt["skill"] >= 1:
                drop(k, 2, "forecast no better than 'price stays the same' for this item",
                     1 / bt["skill"] if bt["skill"] else 0.0, days=days, skill=bt["skill"])
                continue
            ok(2)
            a = analyse_item(self.repo, self.h, market_id, k, now, names.get(k))
            if not a.live or a.observed_at is None:
                drop(k, 3, "no current price", 0.0, days=days, skill=bt["skill"])
                continue
            ok(3)
            dpd = _sz(a.demand)                     # the low end of the estimate
            if dpd is None:
                drop(k, 4, "no sales estimate yet", 0.0, days=days, skill=bt["skill"])
                continue
            if dpd < 1:
                drop(k, 4, "sells too slowly to exit in time", dpd, days=days, skill=bt["skill"], demand_per_day=dpd)
                continue
            ok(4)
            d = f["days"][horizon - 1]
            mu, sd = d["mu"], d["sd"]
            exp_sell = math.exp(mu)          # the forecast's middle (median), not the skew-inflated mean
            buy_below = math.floor(exp_sell * (1 - cut) / (1 + min_roi))
            listings = sorted(current_listings(self.repo, market_id, k, a.observed_at), key=lambda l: l.unit)
            cap = max(1, int(dpd * _share(a.demand) * horizon))   # what you can sell in the window at your share (25% until measured)
            units = cost = 0
            for l in listings:
                if l.unit > buy_below or units >= cap:
                    break
                take = min(l.quantity, cap - units)
                units += take
                cost += take * l.unit
            if not units:
                low = listings[0].unit if listings else None
                drop(k, 5, "nothing listed cheap enough", buy_below / low if low else 0.0, days=days,
                     skill=bt["skill"], buy_below=buy_below, cheapest=low, expected_sell=round(exp_sell))
                continue
            ok(5)
            avg = cost / units
            p = fc.prob_above(mu, sd, avg / (1 - cut))
            if p < min_prob:
                drop(k, 6, f"under {min_prob:.0%} chance of a profit", p, days=days, skill=bt["skill"],
                     prob_profit=round(p, 3), buy_below=buy_below, expected_sell=round(exp_sell))
                continue
            ok(6)
            profit = round(exp_sell * (1 - cut) * units - cost)
            dep = _ah_deposit(risk, market_id, k, units, a.demand)
            profit -= dep["deposit_cost"] or 0
            roi = profit / cost if cost else None
            # the stated rule is "min_roi expected return": buy_below meets it before deposits, so the
            # expected deposit loss can still push a row under it (or into a loss); such a row is dropped
            if roi is None or roi < min_roi:
                drop(k, 7, f"under {min_roi:.0%} return after deposit risk", (roi or 0) / min_roi, days=days,
                     skill=bt["skill"], prob_profit=round(p, 3), roi=round(roi, 4) if roi is not None else None)
                continue
            ok(7)
            opps.append({**dep, "item_key": k, "name": names.get(k), "buy_below": buy_below, "units": units, "cost": cost,
                         "avg_cost": round(avg), "expected_sell": round(exp_sell), "sell_lo": d["lo"], "sell_hi": d["hi"],
                         "expected_profit": profit, "roi": round(roi, 4),
                         "prob_profit": round(p, 3), "horizon_days": horizon, "model": f["model"],
                         "half_life_days": f["half_life_days"], "fair_value": f["fair_value"],
                         "market_value": a.market_value, "demand_per_day": dpd, "backtest": bt,
                         "data_as_of": a.observed_at, **_xs_keys(a.demand)})
        opps.sort(key=lambda o: -o["expected_profit"])
        # trust fields (P3-03): the buy leg is today's listings (the shared buy quote); the sale is a model
        # forecast, so the row is an estimate and its confidence is the lower of the price's and the
        # forecast's own chance of a profit
        tm = TrustModel(self.repo, self.h, market_id, self.clock())
        for o in opps:
            q = tm.buy_price(o["item_key"])
            o.update(q.fields())
            o["conf"] = round(min(q.confidence, o["prob_profit"]), 3)
            o["flags"] = o["flags"] + ["estimate"]
        tot = sum(n for _, n, _ in skills)
        summary = None
        if tot:
            summary = {"items": len(skills), "beats_naive": sum(1 for sk, _, _ in skills if sk < 1),
                       "skill": round(sum(sk * n for sk, n, _ in skills) / tot, 3),
                       "coverage80": round(sum(c * n for _, n, c in skills) / tot, 3), "points": tot}
        funnel = [{"step": "items with daily prices (last 30 days)", "count": len(priced)},
                  {"step": f"{fc.MIN_OBS}+ days of prices", "count": len(enough)},
                  {"step": f"busiest {limit} forecast", "count": len(keys)}]
        funnel += [{"step": g, "count": reached.get(g, 0)} for g in gates]
        if not keys:        # nothing has 10 days yet: the items closest to it, so the list isn't blank
            for r in sorted(priced, key=lambda r: (-r["n"], -(r["u"] or 0)))[:10]:
                misses.append((0, r["n"] / need, {"item_key": r["item_key"], "name": None, "failed": gates[0],
                                                  "reason": f"fewer than {need} days of prices", "days": r["n"]}))
            nm = self.names([m[2]["item_key"] for m in misses])
            for m in misses:
                m[2]["name"] = nm.get(m[2]["item_key"])
        misses.sort(key=lambda m: (-m[0], -m[1]))
        from ..market.demand import add_credits
        return add_credits({"horizon_days": horizon, "cut_rate": cut, "evaluated": len(keys), "opportunities": opps,
                            "deposit_note": DEPOSIT_NOTE,
                            "skipped": [{"reason": r, "count": n} for r, n in skipped.most_common()], "backtest": summary,
                            "funnel": funnel, "near_misses": [m[2] for m in misses[:10]],
                            "history": self._swing_history(market_id, today, need),
                            "rules": {"min_prob": min_prob, "min_roi": min_roi, "capture": 0.25, "min_days": need}},
                           opps)

    def _swing_history(self, market_id: str, today: int, need: int) -> dict:
        """Days of daily prices this house has (last 60 days), the most any one item has, and, while no
        item has `need` yet, the day the first one will if prices keep arriving every day."""
        import datetime as _dt
        r = self.repo.one("SELECT COUNT(DISTINCT day) n, MIN(day) first FROM price_daily WHERE market_id=? AND day>=? "
                          "AND market_value IS NOT NULL", (market_id, today - 59)) or {}
        b = self.repo.one("SELECT MAX(n) n FROM (SELECT COUNT(*) n FROM price_daily WHERE market_id=? AND day>=? "
                          "AND market_value IS NOT NULL AND instr(item_key,'|')=0 GROUP BY item_key)",
                          (market_id, today - 59)) or {}
        best = int(b.get("n") or 0)

        def iso(d: int | None) -> str | None:
            return None if d is None else _dt.datetime.fromtimestamp(d * DAY_MS / 1000, _dt.timezone.utc).date().isoformat()
        short = best < need
        return {"house_days": int(r.get("n") or 0), "first_day": iso(r.get("first")), "item_days_max": best,
                "required_days": need, "short": short, "ready_on": iso(today + need - best) if short else None}

    def has_enchanter(self, market_id: str | None = None) -> bool:
        """Someone with Enchanting; with a market, only a character who can trade there (GB-176)."""
        here = self.characters_at(market_id) if market_id else None
        return any(here is None or int(r["character_id"]) in here for r in self.repo.query(
            "SELECT cp.character_id FROM character_profession cp JOIN profession p USING (profession_id) "
            "WHERE p.name='Enchanting'"))

    def disenchant_value(self, market_id: str, item_id: int, table=None, _cache: dict | None = None) -> dict | None:
        """The item's disenchant outcome (disenchanting/outcome.de_outcome): materials with chance, quantity and
        value at the sell quote after the cut, the expected total, and the rates used (yours / blended / typical).
        None: can't be disenchanted or no material has a price."""
        from ..disenchanting.outcome import de_outcome
        from ..disenchanting.rates import rated_table_for
        table = table if table is not None else rated_table_for(self.repo)
        info = self.repo.items([item_id]).get(item_id) or {}
        cache = _cache if _cache is not None else {}

        def quote(m):                       # the shared sell quote (what a sale fetches), with its trust
            if m not in cache:
                cache[m] = self.sell_quote(market_id, m)
            return cache[m]
        d = de_outcome(info, table, quote, cut=cut_rate(self.house_type(market_id)))
        if not d or d["value"] is None:
            return None
        names_cache = self.names([str(m["item_id"]) for m in d["materials"]])
        for m in d["materials"]:
            m["name"] = names_cache.get(str(m["item_id"]))
        return d

    def disenchant_none_reason(self, item_id: int, table=None) -> str | None:
        """Why disenchant_value gave nothing for an item that is a disenchantable kind (green+ weapon or
        armour): no item level, no band for its level, or no price for its materials. None for any other
        item (the tooltip and the Item page say the same thing, TAB-APPA-010)."""
        from ..disenchanting.rates import rated_table_for
        from ..market.disenchant import DE_CLASSES, DE_QUALITIES, disenchantable_kind
        info = self.repo.items([item_id]).get(item_id) or {}
        cls, q = info.get("class_id"), info.get("quality")
        if cls not in DE_CLASSES or q not in DE_QUALITIES or not disenchantable_kind(cls, info.get("subclass_id")):
            return None
        if not info.get("item_level"):
            return "item level unknown: can't tell what it disenchants into"
        table = table if table is not None else rated_table_for(self.repo)
        if not table.band(info):
            return "no disenchant table covers its item level"
        return "no price for its materials"

    @shared                                   # perf (2026-12): Opportunities (1.3 s warm), the advisor and the page share it
    def disenchant_finder(self, market_id: str, min_roi: float = 0.10, limit: int = 200) -> dict:
        """Weapons and armour on the AH worth buying to disenchant: the cheapest listings vs the average
        value of what disenchanting gives (materials sold at their market value, after the cut)."""
        from ..disenchanting.outcome import de_outcome
        from ..disenchanting.rates import rated_table_for
        from ..market.disenchant import DE_CLASSES, DE_QUALITIES, skill_needed, table_label
        from ..market.history import NEWEST_SCAN_MAX_MS
        now = self.clock()
        table = rated_table_for(self.repo)          # your disenchant rates where you have them (disenchanting/rates.py)
        cut = cut_rate(self.house_type(market_id))
        scans = self.repo.query("""SELECT scope, MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1
                                   AND status='ok' AND source!='ahfyi' AND scope IN ('all','items')
                                   AND observed_at BETWEEN ? AND ? GROUP BY scope""",
                                (market_id, now - NEWEST_SCAN_MAX_MS, now))
        if not scans:
            return {"rows": [], "scan_at": None, "table": None, "cut_rate": cut,
                    "note": "No full scan of this house in the last 12 hours: scan it with the addon, or wait for Blizzard data."}
        newest = max(scans, key=lambda x: x["t"])
        ids = [r["batch_id"] for r in self.repo.query(
            "SELECT batch_id FROM ingest_batch WHERE market_id=? AND scope=? AND observed_at=? AND complete=1",
            (market_id, newest["scope"], newest["t"]))]
        q = ",".join("?" * len(ids))
        rows = self.repo.query(
            f"""SELECT o.item_id, o.item_key, o.unit_buyout, o.quantity, i.name, i.quality, i.item_level, i.class_id,
                       i.subclass_id, i.vendor_sell
                FROM auction_observation o JOIN item i ON i.item_id=o.item_id
                WHERE o.batch_id IN ({q}) AND o.unit_buyout > 0 AND i.class_id IN (2,4) AND i.quality IN (2,3,4)
                  AND NOT (i.class_id=2 AND IFNULL(i.subclass_id, -1)=19)""", ids)
        by: dict[str, dict] = {}
        for r in rows:
            e = by.setdefault(r["item_key"], {"info": r, "listings": []})
            e["listings"].extend([r["unit_buyout"]] * max(1, r["quantity"] or 1))
        cache: dict = {}
        out, mats_seen = [], set()
        for k, e in by.items():
            info = e["info"]
            if info["class_id"] not in DE_CLASSES or info["quality"] not in DE_QUALITIES:
                continue
            d = de_outcome(info, table, lambda m: self.unit_price(market_id, m, cache), cut=cut)
            if not d or d["value"] is None or d["priced_share"] < 0.8:
                continue
            net = d["value"] * (1 - cut)
            buy_below = int(net / (1 + min_roi))
            ls = sorted(e["listings"])
            take = [u for u in ls if u <= buy_below]
            if not take:
                continue
            cost = sum(take)
            vend = info["vendor_sell"] or 0
            mats_seen.update(m["item_id"] for m in d["materials"])
            out.append({"item_id": info["item_id"], "item_key": k, "name": info["name"], "quality": info["quality"],
                        "item_level": info["item_level"], "kind": "weapon" if info["class_id"] == 2 else "armour",
                        "skill": skill_needed(info["item_level"], info["quality"]),
                        "cheapest": ls[0], "units": len(take), "listed": len(ls), "cost": cost, "buy_below": buy_below,
                        "de_value": d["value"], "de_net": round(net), "profit": round(net * len(take) - cost),
                        "profit_each": round(net - cost / len(take)), "roi": round((net * len(take) - cost) / cost, 4),
                        "vendor_sell": vend or None, "vendor_better": vend > net,
                        "materials": d["materials"], "band": d["band"], "rates": d["rates"]["label"],
                        "rates_source": d["rates"]["source"], "rates_n": d["rates"]["n"], "rates_weight": d["rates"]["weight"]})
        names = self.names([str(m) for m in mats_seen])
        tm = TrustModel(self.repo, self.h, market_id, now)
        for o in out:
            for m in o["materials"]:
                m["name"] = names.get(str(m["item_id"]))
            # trust: the item's live listings (buy) and each material's sell quote
            t = combine_quotes([tm.buy_price(o["item_key"])] + [tm.sell_price(m["item_id"]) for m in o["materials"]])
            t.pop("observed_at", None)
            o.update(t)
        out.sort(key=lambda o: -o["profit"])
        return {"rows": out[:limit], "scan_at": newest["t"], "cut_rate": cut, "min_roi": min_roi,
                "table": table_label(table), "my_rates": table.use_mine,
                "rates_used": {k: sum(1 for o in out[:limit] if o["rates_source"] == k) for k in ("yours", "blended", "typical")},
                "has_enchanter": self.has_enchanter(market_id),
                "deposit_note": "deposits not included: the materials' AH deposits (lost when a listing expires) "
                                "are not taken off the profit",
                "notes": ["value = the average outcome of one disenchant; a single one can give less (or a shard)",
                          "rates per item band: 'your rates (n)' from n of your own disenchants (Disenchant Tracker), "
                          "'blended' with typical below that, else 'typical' (Settings: Use my disenchant rates)",
                          "deposits not included: the materials' AH deposits (lost when a listing expires) are not "
                          "taken off the profit (GB-174)",
                          "materials valued at their market value now (else 30-day median) after the AH cut, as if you sell them",
                          "buy at or below 'Buy ≤' for at least your minimum return"]}

    # ── flips / signals / capital ───────────────────────────────────────────
    SIGNAL_WATCH_ROWS = 400        # WATCH ("no edge") rows are listed for this many of the busiest items
    LEGACY_SCAN_ROWS = 400         # the old scan: this many of the busiest keys (kept inside the full scan)

    @shared
    def flips(self, market_id: str, strategy: str = "balanced", limit_items: int | None = None,
              short_history: bool | None = None) -> dict:
        """short_history None = the saved choice (Flipping page toggle; the addon's Deals tab follows it).

        limit_items None or 0 (the default) = every item of the house with a daily price in the last 30
        days, so every item that has a current price is evaluated (one without is rejected as "no current
        price", as before). It used to be the 400 items with the most units listed, which on a real house
        hid most of the opportunities: thin, high-value items are never among the 400 biggest stacks.
        Random-enchant variants of gear (keys "id|suffix") beyond the 400 busiest keys are counted in
        `scan.variants_skipped`, not scanned: on a real house they are 38,000 one-listing keys (28 s
        instead of 6 s) whose sales estimates can include relisted auctions. The 400 busiest keys of the
        old scan are always included, so nothing that was evaluated before is dropped.
        A positive limit_items is the old behaviour: that many keys, most units first.

        `signals` holds every signal that says something (BUY_NOW, STOCKPILE, AVOID, SELL_NOW, HOLD) and, as
        before, the "nothing to do" WATCH rows of the SIGNAL_WATCH_ROWS busiest items only
        (`signals_watch_omitted` counts the rest)."""
        from collections import Counter
        if not isinstance(strategy, str) or strategy not in STRATEGIES:     # was a KeyError (SVC-010 / GB-114)
            raise ValueError(f"unknown strategy {strategy!r}; one of {', '.join(STRATEGIES)}")
        st = STRATEGIES[strategy]
        if short_history is None:
            short_history = bool(self.repo.get_setting("flip.short_history", False))
        ht = self.house_type(market_id)
        today = epoch_day(self.clock())
        limit = int(limit_items or 0)
        scan_all = limit <= 0
        since = today - 30

        def busiest(n: int, only_items: bool) -> list[str]:
            return busiest_keys(self.repo, market_id, since, today, n, only_items)
        variants_skipped = 0
        if scan_all:
            # what the old scan covered (the LEGACY_SCAN_ROWS busiest keys, variants included: on a small house
            # that is everything) plus every item key: nothing that was scanned before is dropped
            # one statement (perf, 2026-12): every key busiest first; the order is total (u DESC, item_key), so its
            # first LEGACY_SCAN_ROWS and its plain item keys are exactly what the two filtered statements returned
            every = busiest(-1, False)
            keys = list(dict.fromkeys(every[:self.LEGACY_SCAN_ROWS] + [k for k in every if "|" not in k]))
            # the variants that could have a current price (a daily price today or yesterday) and aren't scanned
            r = self.repo.one("SELECT COUNT(DISTINCT item_key) n FROM price_daily WHERE market_id=? AND day>=? "
                              "AND instr(item_key,'|')>0", (market_id, today - 1))
            variants_skipped = max(0, int((r or {}).get("n") or 0) - sum(1 for k in keys if "|" in k))
        else:
            keys = busiest(limit, False)
        names = self.names(keys)
        opps, signals, reasons = [], [], Counter()
        n_seen = watch_omitted = 0
        try:
            from ..market.impact import calibrate
            impact = calibrate(self.repo, market_id, self.clock())
        except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the page
            impact = None
        from ..market.expiry import DepositRisk
        risk = DepositRisk(self.repo, self.clock(), FEES)
        risk_in: dict = {}                               # item_key -> (demand, units listed cheaper than the resale)
        model = TrustModel(self.repo, self.h, market_id, self.clock())
        from ..flipping.engine import needs_slow_decline
        from ..market.watch import item_slow_decline
        from ..market.prefetch import scope as _prefetch
        with _prefetch(self.repo, market_id, keys, self.clock()):         # per-house bulk reads (GB-048)
            for k in keys:
                a = analyse_item(self.repo, self.h, market_id, k, self.clock(), names.get(k))
                model._a[k] = a
                # the slow-decline verdict (market/watch.py), read once per item and only where evaluate_flip uses it
                slow = item_slow_decline(self.repo, market_id, k, a.observed_at) \
                    if a.observed_at and needs_slow_decline(a) else None
                o, why = evaluate_flip(self.repo, a, st, house_type=ht, fee_model=FEES, short_history=short_history,
                                       impact=impact, slow_decline=slow)
                if o:
                    od = o.to_dict()
                    # trust fields (market/quote.py): the buy leg is the live listings; conf is the row's own
                    bq = model.buy_price(k)
                    od.update(bq.fields())
                    od["conf"] = od["confidence"]
                    if od.get("provisional") and "provisional" not in od["flags"]:
                        od["flags"].append("provisional")
                    od["sell_quote"] = model.sell_price(k).to_dict()
                    opps.append(od)
                    from ..market.expiry import cheaper_units
                    risk_in[k] = (a.demand, cheaper_units(current_listings(self.repo, market_id, k, a.observed_at),
                                                          o.expected_resale_unit, o.units_available))
                else:
                    for w in why[:1]:
                        reasons[reason_group(w)] += 1
                s = signal_for(a, flip=o)
                n_seen += 1
                if s.signal == "WATCH" and a.live and n_seen > self.SIGNAL_WATCH_ROWS:
                    watch_omitted += 1                   # "no edge" for a quiet item: counted, not listed
                    continue
                if s.signal != "WATCH" or a.live:
                    sq = model.sell_price(k)
                    signals.append({"item_key": k, "name": names.get(k), **s.__dict__, "market_value": a.market_value,
                                    "median_30d": a.hist_median_30d, "observed_at": a.observed_at,
                                    **sq.fields(), "conf": s.confidence})
        opps.sort(key=lambda o: -o["expected_net_profit"])
        from ..market.deposits import apply_to_opportunities
        from ..money import format_copper
        apply_to_opportunities(self.repo, opps, market_key=None, market_id=market_id, units_key="units_available",
                               fmt=format_copper)
        from ..market.expiry import apply as apply_deposit_risk
        kept = []
        for o in opps:                                   # expected deposit cost: lost on each expiry before a sale
            dm, cheaper = risk_in.get(o["item_key"], (None, 0))
            iid = split_item_key(o["item_key"])[0]
            # GI-013: an expectation, not the all-sell maximum: the expected share sells, the rest at vendor price
            sell = risk.sell_through(market_id, iid, o["units_available"], dm, cheaper, horizon_days=o.get("horizon_days"))
            apply_deposit_risk(o, risk.assess(market_id, iid, o["units_available"], dm, cheaper),
                               profit_key="expected_net_profit", cost_key="acquisition_cost", sell=sell,
                               net_revenue=o["expected_net_profit"] + o["acquisition_cost"], units=o["units_available"],
                               salvage_unit=risk.vendor_sell(iid))
            if o["expected_net_profit"] <= 0:
                reasons["no expected profit after sell-through and deposits"] += 1
                continue
            roi = cast(dict, o).get("roi")
            if roi is not None and roi < st.min_roi:            # the strategy's own minimum (TAB-APPB-002)
                reasons["return under this strategy's minimum after sell-through and deposits"] += 1
                continue
            kept.append(o)
        opps = kept
        opps.sort(key=lambda o: -o["expected_net_profit"])
        from ..flipping import scorecard as _sc          # rules the Scorecard demoted: marked, ranked last
        demoted = _sc.apply(self, market_id, opps, signals)
        return {"strategy": st.__dict__, "opportunities": opps, "signals": signals, "evaluated": len(keys),
                "scan": {"all_items": scan_all, "limit_items": None if scan_all else limit,
                         "variants_skipped": variants_skipped,
                         "basis": ("every item with a daily price in the last 30 days on this house, and the "
                                   f"{self.LEGACY_SCAN_ROWS} busiest keys of any kind; other random-enchant variants of "
                                   f"gear are not scanned ({variants_skipped} priced today or yesterday)"
                                   if scan_all else
                                   f"the {limit} items with the most units listed in the last 30 days")},
                "signals_watch_omitted": watch_omitted,
                "demoted_rules": demoted,
                "short_history": short_history, "provisional": sum(1 for o in opps if o.get("provisional")),
                "rejected": sum(reasons.values()),
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate, "house_type": ht, "rate": cut_rate(ht)}, "impact_model": impact}

    # ── profession shuffles ─────────────────────────────────────────────────
    def shuffles(self, market_id: str, *, character_id: int | None = None, depth: int = 3,
                 min_roi: float = 0.05, disenchant: bool = True) -> dict:
        from ..crafting.shuffle import DE_CLASSES, DE_QUALITIES, Price, ShuffleEngine
        now = self.clock()
        cut = cut_rate(self.house_type(market_id))
        chars = {c["character_id"]: c["name"] for c in self.repo.characters()}
        here = self.characters_at(market_id)          # recipes and enchanters only of characters at this market (GB-176)
        scope = [character_id] if character_id else [c for c in chars if int(c) in here]
        owner: dict[int, str] = {}
        for cid in scope:
            for rid in self.repo.known_recipe_ids(cid):
                owner.setdefault(rid, chars.get(cid, str(cid)))
        recipes = [r for r in self.repo.recipes() if r.recipe_id in owner]
        enchanters = [chars.get(cid) for cid in scope
                      if any(p["name"] == "Enchanting" for p in self.repo.character_professions(cid))]
        cache: dict[int, Price | None] = {}
        seen: dict[int, object] = {}                    # item -> its analysis (deposit estimate below)

        model = TrustModel(self.repo, self.h, market_id, now)
        buy_cache: dict[int, Price | None] = {}
        quotes: dict[tuple[str, int], object] = {}

        def _words(q, a) -> str:
            if q.basis == "live":
                return "AH now" if "lone_high" not in q.flags else f"AH now (only {a.listings} listed)"
            if q.basis == "median":
                return (f"AH {q.days}-day median" + (" (current price spiked)" if a.live else ""))
            return f"AH last seen ({q.label})"

        def ah(item: int) -> Price | None:
            """The SELL leg: outlier-guarded, min(median, last seen) when not current (market/quote.py)."""
            if item not in cache:
                a = model.analysis(item)
                seen[item] = a
                q = model.sell_price(item)
                quotes[("sell", item)] = q
                v, basis = q.value, _words(q, a)
                if v and (a.units or 0) <= 2 and a.days_of_history < 7:
                    basis += " (thin)"            # one or two listings, little history: not a sell price
                from ..market.demand import share as _share
                cache[item] = Price(v, basis, q.observed_at, a.demand.get("units_per_day"), a.units,
                                    _share(a.demand), q.confidence, q.flags, q.age_s,
                                    share_basis=a.demand.get("share_basis"),
                                    demand_external=_xs_keys(a.demand).get("demand_external")) if v else None
            return cache[item]

        def ah_buy(item: int) -> Price | None:
            """The BUY leg: live listings as they are (a lone high listing is the price, GI-003); not
            current -> max(median, last seen), flagged stale/diverging (GI-002)."""
            if item not in buy_cache:
                a = model.analysis(item)
                seen.setdefault(item, a)
                q = model.buy_price(item)
                quotes[("buy", item)] = q
                from ..market.demand import share as _share
                buy_cache[item] = Price(q.value, _words(q, a), q.observed_at, a.demand.get("units_per_day"), a.units,
                                        _share(a.demand), q.confidence, q.flags, q.age_s,
                                        share_basis=a.demand.get("share_basis"),
                                        demand_external=_xs_keys(a.demand).get("demand_external")) if q.value else None
            return buy_cache[item]

        items_info: dict[int, dict] = {}

        def info(item: int) -> dict:
            if item not in items_info:
                items_info[item] = self.repo.items([item]).get(item) or {}
            return items_info[item]

        bands = self.repo.query("SELECT * FROM disenchant_band")
        mats: dict[str, list[tuple[int, float]]] = {}
        for m in self.repo.query("SELECT band_id, item_id, per_disenchant FROM disenchant_material"):
            mats.setdefault(m["band_id"], []).append((m["item_id"], m["per_disenchant"]))

        def de(item: int):
            i = info(item)
            if i.get("class_id") not in DE_CLASSES or i.get("quality") not in DE_QUALITIES or not i.get("item_level"):
                return None
            if i.get("class_id") == 2 and i.get("subclass_id") == 19:     # wands can't be disenchanted
                return None
            for b in bands:
                if (b["item_class"] == i["class_id"] and b["quality"] == i["quality"]
                        and (b["min_level"] or 0) <= i["item_level"] <= (b["max_level"] or 999)):
                    return mats.get(b["band_id"])
            return None

        vsell = {r["item_id"]: r["vendor_sell"] for r in self.repo.query(
            "SELECT item_id, vendor_sell FROM item WHERE vendor_sell > 0")}
        vbuy = {i: v[0] for i, v in self.repo.vendor_buy_prices().items()}
        eng = ShuffleEngine(recipes=recipes, ah_price=ah, vendor_buy=vbuy, vendor_sell=vsell, disenchant=de, cut=cut,
                            can_disenchant=disenchant and bool(enchanters), recipe_owner=owner, ah_buy=ah_buy)
        # start from anything a known recipe uses, plus disenchantable gear on the AH
        starts = set(eng.uses)
        if disenchant and enchanters:
            starts |= {int(r["item_key"]) for r in self.repo.query(
                """SELECT DISTINCT p.item_key FROM price_daily p JOIN item i ON i.item_id = CAST(p.item_key AS INTEGER)
                   WHERE p.market_id=? AND p.day>=? AND instr(p.item_key,'|')=0 AND i.class_id IN (2,4)
                     AND i.quality IN (2,3,4)""", (market_id, epoch_day(now) - 14))}
        found = eng.shuffles(sorted(starts), depth=max(1, min(depth, 4)), min_roi=min_roi)
        found.sort(key=lambda f: -f["profit_per_run"])
        found = found[:200]
        self._shuffle_deposits(market_id, now, found, cache, seen)
        found.sort(key=lambda f: -f["profit_per_run"])
        for f in found:                                 # trust: the weakest leg (every buy and AH sale)
            legs = [quotes.get(("buy", b["item"])) for b in f.get("buys") or [] if b.get("kind") == "ah"]
            legs += [quotes.get(("sell", x["item"])) for x in f["sells"] if x["how"] == "AH"]
            t = combine_quotes(legs)
            t.pop("observed_at", None)
            f.update(t)
        ids = {f["start_item"] for f in found}
        for f in found:
            for x in f["sells"]:
                ids.add(x["item"])
        def collect(d):
            ids.add(d["item"])
            for c in d.get("children", []) + d.get("other_reagents", []):
                collect(c)
        for f in found:
            collect(f["route"])
        nm = self.names({str(i) for i in ids})          # Forever's catalog names where the item table has none
        names = {i: nm.get(str(i)) for i in ids}
        out = {"shuffles": found[:200], "names": {str(k): v for k, v in names.items()}, "cut_rate": cut,
                "recipes_known": len(recipes), "enchanters": enchanters, "starts_considered": len(starts),
                "disenchant_bands": len(bands), "depth": depth,
                "notes": ["what you buy is priced at what is listed now (not current: the higher of the median and "
                          "the last price seen, flagged); what you sell at the market value, guarded against a few "
                          "high listings (not current: the lower of the median and the last price seen)",
                          "prices are AH market values (or medians) and recorded vendor prices; they move",
                          "crafted outputs use the recipe's expected yield",
                          "disenchant results are Everloot's player-reported averages per item band",
                          "skill requirements for disenchanting aren't checked"]}
        # TSM's figures shaped a sell (or buy) rate somewhere in a route: the credits once at the top level
        kinds: list = []

        def marks(d):
            if isinstance(d, dict):
                if d.get("demand_external"):
                    kinds.append(d["demand_external"])
                for v in d.values():
                    marks(v)
            elif isinstance(d, list):
                for v in d:
                    marks(v)
        marks(out["shuffles"])
        if kinds:
            from ..market.demand import external_credits
            out["credits"] = external_credits(kinds)
        return out

    def _shuffle_deposits(self, market_id: str, now: int, found: list[dict], prices: dict, seen: dict) -> None:
        """Expected deposit cost (market/expiry.py) of what one run of each shuffle lists on the AH,
        taken off its profit per run and per unit."""
        import math
        from ..market.expiry import DepositRisk, cheaper_units
        risk = DepositRisk(self.repo, now, FEES)
        cheaper: dict[int, int] = {}
        for f in found:
            lines, total, known = [], 0, False
            runs = f.get("first_uses") or 1
            for x in f["sells"]:
                if x["how"] != "AH" or x["qty"] <= 0:
                    continue
                a, pr = seen.get(x["item"]), prices.get(x["item"])
                if x["item"] not in cheaper:
                    cheaper[x["item"]] = (cheaper_units(current_listings(self.repo, market_id, str(x["item"]), a.observed_at), pr.value)
                                          if a is not None and pr is not None and a.live and a.observed_at else 0)
                q = x["qty"] * runs
                n = max(1, math.ceil(q - 1e-9))
                est = risk.assess(market_id, x["item"], n, a.demand if a is not None else None, cheaper[x["item"]])
                if est.get("known") and n > q:          # a fraction of a unit per run: that share of one listing
                    est["cost"] = round(est["cost"] * q / n)
                est["item"] = x["item"]
                lines.append(est)
                if est.get("known"):
                    total += est["cost"]
                    known = True
            f["deposit_risk"] = {"known": known, "cost": total, "lines": lines, "estimate": True,
                                 "basis": "; ".join(f"item {e['item']}: {e['basis']}" for e in lines) or "nothing listed on the AH"}
            if known:
                f["profit_per_run_before_deposit"] = f["profit_per_run"]
                f["profit_per_run"] = round(f["profit_per_run"] - total, 1)
                f["profit_per_unit"] = round(f["profit_per_unit"] - total / runs, 1)
                if f.get("spend_per_unit"):
                    f["roi"] = round(f["profit_per_unit"] / f["spend_per_unit"], 4)

    def vendor_flips(self, market_id: str, limit: int = 25, with_skipped: bool = False):
        """Unlimited vendor items that sell on the AH for more than they cost, after the cut.

        Asking prices aren't sales: anyone can list a white axe at 20g. So the sell price is what the
        item actually leaves the AH at (auctions gone early between Blizzard snapshots, median over 7
        days), never above today's market value or the 30-day median, and an item needs that evidence
        of selling, no more than 14 days of stock already listed at that pace, and is flagged when its
        cheapest listing has sat unsold for a day. Ranked by profit per day at 25% of that pace."""
        from collections import Counter
        cut = cut_rate(self.house_type(market_id))
        vend = self.repo.vendor_buy_prices()
        skipped: Counter = Counter()
        if not vend:
            return ([], []) if with_skipped else []
        have = {int(r["item_key"]) for r in self.repo.query(
            "SELECT DISTINCT item_key FROM price_daily WHERE market_id=? AND instr(item_key,'|')=0", (market_id,))}
        names = self.repo.items([i for i in vend if i in have])
        out = []
        from ..market.expiry import DepositRisk
        risk = DepositRisk(self.repo, self.clock(), FEES)   # expected deposit loss per unit (GB-174, decision 6)
        # pass 1: every vendor item's analysis inside one per-house scope (market/prefetch.py), and the asking-price
        # test; pass 2 reads what cleared for the survivors in bulk (cleared_many), then decides as before, in order
        from ..market.prefetch import scope as _prefetch
        cands = []
        with _prefetch(self.repo, market_id, [str(i) for i in vend if i in have], self.clock()):
            for iid, (price, source, _) in vend.items():
                if iid not in have:
                    continue
                a = analyse_item(self.repo, self.h, market_id, str(iid), self.clock(), (names.get(iid) or {}).get("name"))
                asks = [v for v in (a.market_value if a.live else None, a.hist_median_30d) if v]
                if not asks:
                    continue
                ask = min(asks)
                if int(ask * (1 - cut)) <= price:
                    continue                               # not even the asking price pays
                cands.append((iid, price, source, a, ask))
        cleared = self.cleared_many(market_id, [str(c[0]) for c in cands])
        # the filters that come before the cheapest listing's age is read, in candidate order; a skip is kept as an
        # entry (not counted yet) so the count's insertion order stays what one loop over every candidate gave
        pre: list = []
        for iid, price, source, a, ask in cands:
            cl = cleared[str(iid)]
            if cl is not None:
                if not cl["units"]:
                    pre.append((None, "listed above vendor price, but none sold in 7 days"))
                    continue
                sell, per_day, basis = min(ask, cl["sold_unit"]), cl["per_day"], "sold price (7 days, as the demand model counts sales)"
            else:
                per_day = a.demand.get("units_per_day")
                if not per_day:
                    pre.append((None, "no sign it sells (needs Blizzard snapshots or two full scans)"))
                    continue
                sell, basis = ask, "market value (no sale prices yet)"
            if per_day < 0.5:
                pre.append((None, "sells under one every two days"))
                continue
            supply_days = round((a.units or 0) / per_day, 1) if per_day else None
            if supply_days is not None and supply_days > 14:
                pre.append((None, "already 14+ days of stock listed at the current sales pace"))
                continue
            pre.append(((iid, price, source, a, ask, sell, per_day, basis, supply_days), None))
        # the age is read for the survivors only, in one bulk call
        ages = self.cheapest_listing_ages_h(market_id, {str(e[0][0]): e[0][3].observed_at for e in pre
                                                        if e[0] is not None and e[0][3].observed_at})
        for surv, reason in pre:
            if surv is None:
                skipped[reason] += 1
                continue
            iid, price, source, a, ask, sell, per_day, basis, supply_days = surv
            stuck_h = ages.get(str(iid))
            net = int(sell * (1 - cut))
            if net <= price:
                skipped["sells, but not for more than the vendor price after the cut"] += 1
                continue
            from ..market.demand import share as _share
            daily_units = per_day * _share(a.demand)
            suggest = max(1, round(daily_units * 3))
            dep = _ah_deposit(risk, market_id, str(iid), suggest, a.demand)
            # per unit: the expected deposit lost on the suggested stack (deposit x expected expiries) / units
            dep_unit = (dep["deposit_cost"] or 0) / suggest
            if net - price - dep_unit <= 0:
                skipped["no profit after the expected deposit loss"] += 1
                continue
            info = names.get(iid) or {}
            warn = None
            if (info.get("class_id") in (2, 4) and (info.get("quality") or 0) <= 1 and sell > 5 * price):
                warn = "white/grey gear far above its vendor price: check the item page before stocking up"
            if stuck_h is not None and stuck_h >= 24:
                warn = (warn + "; " if warn else "") + f"the cheapest listing has sat unsold for {int(stuck_h)}h"
            ppu = round(net - price - dep_unit)
            out.append({**dep, "item_id": iid, "name": a.name, "vendor_price": price, "vendor_source": source,
                        "ah_value": sell, "ask": ask, "basis": basis, "deposit_per_unit": round(dep_unit, 2),
                        "profit_per_unit": ppu, "roi": round((net - price - dep_unit) / price, 3) if price else None,
                        "sold_per_day": per_day, "profit_per_day": round((net - price - dep_unit) * daily_units),
                        "supply_days": supply_days, "cheapest_age_h": stuck_h,
                        "suggest_units": suggest,
                        "demand_per_day": a.demand.get("units_per_day"), "units_listed": a.units,
                        **_xs_keys(a.demand),
                        "warn": warn, "observed_at": a.observed_at})
        _trust_rows(TrustModel(self.repo, self.h, market_id, self.clock()), out, sell="item_id", keep_basis=True)
        out = sorted(out, key=lambda x: -x["profit_per_day"])[:limit]
        if with_skipped:
            return out, [{"reason": r, "count": n} for r, n in skipped.most_common()]
        return out

    def vendor_flips_both(self, market_id: str, limit: int = 100) -> dict:
        """Both directions: buy from a vendor (unlimited stock) and sell on the AH, and buy AH listings
        priced below what a vendor pays for them."""
        to_ah, skipped = self.vendor_flips(market_id, limit, with_skipped=True)
        last = self.repo.one("""SELECT batch_id, observed_at FROM ingest_batch WHERE market_id=? AND complete=1
                                AND scope='all' AND status='ok' AND source!='ahfyi' ORDER BY observed_at DESC LIMIT 1""",
                             (market_id,))
        to_vendor: list[dict] = []
        doubtful: list[dict] = []
        from ..market.history import NEWEST_SCAN_MAX_MS
        now = self.clock()
        scan_age_h = round((now - last["observed_at"]) / 3_600_000, 1) if last else None
        stale = bool(last) and now - last["observed_at"] > NEWEST_SCAN_MAX_MS     # GI-045: listings that old are gone
        if last and not stale:
            # each listing at its exact unit price (GI-065: a stack of 200 for 37c is 0.185c a unit, not the 1c
            # stored as its whole-copper unit), grouped by item and unit as before
            groups: dict[tuple, dict] = {}
            for r in self.repo.query(
                    """SELECT o.item_id, i.name, i.quality, i.vendor_sell, o.unit_buyout, o.stack_buyout, o.quantity
                       FROM auction_observation o JOIN item i ON i.item_id=o.item_id
                       WHERE o.batch_id=? AND o.unit_buyout IS NOT NULL AND i.vendor_sell > 0
                       AND i.vendor_sell * o.quantity > COALESCE(o.stack_buyout, o.unit_buyout * o.quantity)""",
                    (last["batch_id"],)):
                u = exact_unit(r["unit_buyout"], r["stack_buyout"], r["quantity"])
                g = groups.setdefault((r["item_id"], u), {**{k: r[k] for k in ("item_id", "name", "quality", "vendor_sell")},
                                                          "unit_buyout": u, "qty": 0, "n": 0})
                g["qty"] += r["quantity"]
                g["n"] += 1
            rows = [groups[k] for k in sorted(groups)]
            agg: dict[int, dict] = {}
            for r in rows:
                # GI-045: a minimum return per unit: 5% or 50c (a 0.09% "flip" isn't worth the trip)
                gain = r["vendor_sell"] - r["unit_buyout"]
                if gain < AH_TO_VENDOR_MIN_C and gain < AH_TO_VENDOR_MIN_ROI * r["unit_buyout"]:
                    continue
                a = agg.setdefault(r["item_id"], {"item_id": r["item_id"], "name": r["name"], "quality": r["quality"],
                                                  "vendor_sell": r["vendor_sell"], "units": 0, "cost": 0,
                                                  "cheapest": r["unit_buyout"], "max_unit": 0, "listings": 0})
                a["units"] += r["qty"]
                a["cost"] += r["qty"] * r["unit_buyout"]
                a["max_unit"] = max(a["max_unit"], r["unit_buyout"])
                a["listings"] += r["n"]
            for a in agg.values():
                a["profit"] = a["units"] * a["vendor_sell"] - a["cost"]
                a["roi"] = round(a["profit"] / a["cost"], 3) if a["cost"] else None
            ranked = sorted(agg.values(), key=lambda a: -a["profit"])
            from ..market.vendor_check import check as vendor_check
            vendor_check(self.repo, market_id, ranked, now)
            # a vendor price in doubt (not confirmed by your client, or the market says otherwise) is no trade:
            # shown apart, never in Opportunities, alerts, the briefing or the game's list
            doubtful = [a for a in ranked if a.get("vendor_doubt")][:limit]
            to_vendor = [a for a in ranked if not a.get("vendor_doubt")][:limit]
            _trust_rows(TrustModel(self.repo, self.h, market_id, self.clock()), to_vendor, buy="item_id")
        from ..market.demand import payload_credits
        xs = payload_credits(to_ah)                  # the provider credit, when a Sells/day is TSM's
        return {**({"credits": xs} if xs else {}),
                "vendor_to_ah": to_ah, "vendor_to_ah_skipped": skipped, "ah_to_vendor": to_vendor,
                "ah_to_vendor_doubtful": doubtful,
                "scan_at": last["observed_at"] if last else None, "scan_age_h": scan_age_h, "scan_stale": stale,
                "ah_to_vendor_min": {"copper": AH_TO_VENDOR_MIN_C, "roi": AH_TO_VENDOR_MIN_ROI},
                **({"ah_to_vendor_note": f"your latest full scan is {scan_age_h} h old (over "
                                         f"{NEWEST_SCAN_MAX_MS // 3_600_000} h): scan again to see listings below "
                                         f"vendor price"} if stale else {}),
                "cut_rate": cut_rate(self.house_type(market_id)),
                "notes": ["vendor prices: unlimited stock only, as recorded by the addon or Everloot",
                          "vendor -> AH sells at what the item actually left the AH at (7 days), never at the asking price alone",
                          "AH -> vendor uses the listings in your latest full scan (only when it is under 12 h old); others "
                          "may buy them first; at least 5% or 50c a unit"]}

    def capital_plan(self, market_id: str, strategy: str, rules: CapitalRules, include_demoted: bool = False) -> dict:
        """Capital allocation over the strategy's rows. Rows from rules the Scorecard demoted are left out (as the
        Flipping table hides them and Rank by gold per day skips them) unless include_demoted (TAB-APPB-003)."""
        from ..flipping.engine import FlipOpportunity
        f = self.flips(market_id, strategy)
        import dataclasses
        fields = {x.name for x in dataclasses.fields(FlipOpportunity)}   # rows carry extra keys (deposits, demotion)
        rows = [o for o in f["opportunities"] if include_demoted or not o.get("demoted")]
        opps = [FlipOpportunity(**{k: v for k, v in o.items() if k in fields}) for o in rows]
        allocs, summ = allocate(opps, rules)
        summ["demoted_skipped"] = len(f["opportunities"]) - len(rows)
        out = [dict(a.__dict__) for a in allocs]
        _copy_trust(out, {o["item_key"]: o for o in f["opportunities"]}, lambda a: a.get("item_key"))
        return {"allocations": out, "summary": summ, "strategy": strategy}

    def scorecard(self, market_id: str, horizon_days: int = 7) -> dict:
        """How past BUY signals turned out: price after `horizon_days` vs the price when the signal fired,
        after the AH cut. Signals newer than the horizon are 'pending'."""
        cut = cut_rate(self.house_type(market_id))
        now = self.clock()
        rows = self.repo.query("SELECT * FROM deal_alert WHERE kind='buy_signal' AND market_id=? ORDER BY created_at DESC "
                               "LIMIT 500", (market_id,))
        out, wins, done, rets, hind = [], 0, 0, [], 0
        for r in rows:
            age = (now - r["created_at"]) / DAY_MS
            entry = r["value"]
            d0 = epoch_day(r["created_at"])
            res = {"item_key": r["item_key"], "title": r["title"], "at": r["created_at"], "entry": entry}
            if not entry:
                continue
            if age < horizon_days:
                later = self.repo.one("SELECT MAX(market_value) hi FROM price_daily WHERE market_id=? AND item_key=? "
                                      "AND day>?", (market_id, r["item_key"], d0))
                res.update(status="pending", best_so_far=later["hi"] if later else None)
            else:
                # GB-171: the price at the horizon is the newest day AFTER the signal day and within the horizon
                # (never a day before the signal), and the window must hold a price (hi) at all
                later = self.repo.one("""SELECT MAX(market_value) hi, (SELECT market_value FROM price_daily
                                         WHERE market_id=? AND item_key=? AND day>? AND day<=? AND market_value>0
                                         ORDER BY day DESC LIMIT 1) at_h
                                         FROM price_daily WHERE market_id=? AND item_key=? AND day>? AND day<=?""",
                                      (market_id, r["item_key"], d0, d0 + horizon_days, market_id, r["item_key"], d0,
                                       d0 + horizon_days))
                if not later or not later["at_h"] or not later["hi"]:
                    res.update(status="no data")
                else:
                    ret = later["at_h"] * (1 - cut) / entry - 1
                    best = later["hi"] * (1 - cut) / entry - 1
                    # GI-048: a win is judged at the horizon (an exit you can plan), not at the best price
                    # in hindsight; the hindsight best is kept for reference only
                    res.update(status="win" if ret > 0 else "loss", return_at_horizon=round(ret, 4),
                               best_return_hindsight=round(best, 4), price_at_horizon=later["at_h"], best_price=later["hi"])
                    done += 1
                    wins += ret > 0
                    hind += best > 0
                    rets.append(ret)
            out.append(res)
        rets.sort()
        return {"signals": out, "evaluated": done, "wins": wins, "hit_rate": round(wins / done, 3) if done else None,
                "hindsight_rate": round(hind / done, 3) if done else None,
                "median_return": rets[len(rets) // 2] if rets else None, "horizon_days": horizon_days, "cut_rate": cut,
                "note": f"A win = the price {horizon_days} days after the signal, after the AH cut, is above the signal "
                        "price (the exit you could have planned). 'Hindsight' = it was above it on some day within the "
                        "horizon: optimistic, for reference only. Signals are recorded from when the alerts feature "
                        "started running."}

    def scorecard_rules(self, market_id: str, horizon_days: int = 7) -> dict:
        """Scorecard v2 (flipping/scorecard.py): per rule, after fees, vs a random pick."""
        from ..flipping import scorecard as _sc
        return _sc.evaluate(self, market_id, horizon_days)

    def capital_rank(self, market_id: str, source: str = "flips", *, strategy: str = "balanced",
                     bankroll: int | None = None, max_item_pct: float | None = None,
                     max_group_pct: float | None = None, include_demoted: bool = False,
                     include_check: bool = False) -> dict:
        """Profit per gold per day, quarter-Kelly sizes and test buys (flipping/capital.py) for the
        Flipping page (source=flips) or Neutral/Faction flips (source=cross)."""
        from ..flipping import capital
        if source == "cross":
            opps = self.cross_ah(market_id)["opportunities"]
            rows = [r for r in capital.rows_from_cross(opps) if include_check or not r["check"]]
            skipped = len(opps) - len(rows)
            skip_note = f"{skipped} row(s) with a return over 300% left out (tick to include)" if skipped else None
        else:
            opps = self.flips(market_id, strategy)["opportunities"]
            rows = [r for r in capital.rows_from_flips(opps) if include_demoted or not r["demoted"]]
            skipped = len(opps) - len(rows)
            skip_note = f"{skipped} row(s) from rules the Scorecard demoted left out" if skipped else None
        caps = {k: v for k, v in (("max_item_pct", max_item_pct), ("max_group_pct", max_group_pct)) if v}
        res = capital.rank(self, rows, "flips", bankroll_override=bankroll, **caps)
        res.update(source=source, strategy=strategy if source == "flips" else None, left_out=skip_note)
        by_key = {(f"{o['item_key']}|{o['direction']}" if source == "cross" else o["item_key"]): o for o in opps}
        _copy_trust(res.get("rows") or [], by_key, lambda r: r.get("key"))
        return res


def _xs_keys(d: dict | None) -> dict:
    from ..market.demand import external_keys
    return external_keys(d)

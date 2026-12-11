"""Services: overview, briefing and content events (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

from ..money import format_copper
from statistics import median

from ..flipping.engine import check_alerts
from ..market.history import epoch_day

from ._common import ServicesPart


class OverviewMixin(ServicesPart):
    # ── overview ────────────────────────────────────────────────────────────
    # ── briefing, scorecard, my items ───────────────────────────────────────
    def briefing(self, market_id: str) -> dict:
        """A short written summary of the latest scan, built from fixed rules over your data."""
        now = self.clock()
        last = self.repo.query("""SELECT batch_id, observed_at, source, rows_accepted FROM ingest_batch
                                  WHERE market_id=? AND complete=1 AND scope='all' AND status='ok' AND source!='ahfyi'
                                  ORDER BY observed_at DESC LIMIT 2""", (market_id,))
        items = [x for x in self.search_items(market_id, limit=300) if x["live"]]

        def notable(x):            # real moves: a week+ of history, a real price, enough stock, a name
            return (x["deviation"] is not None and "thin_market" not in x["flags"] and x.get("name")
                    and (x.get("days_of_history") or 0) >= 7 and (x.get("current") or 0) >= 100
                    and (x.get("units") or 0) >= 20)
        drops = sorted((x for x in items if notable(x) and x["deviation"] <= -0.15), key=lambda x: x["deviation"])[:5]
        rises = sorted((x for x in items if notable(x) and 0.25 <= x["deviation"] <= 5),
                       key=lambda x: -x["deviation"])[:5]
        fl = self.flips(market_id, self.repo.get_setting("flip_strategy") or "balanced")
        buys = [x for x in fl["signals"] if x.get("signal") == "BUY_NOW"]
        vf = self.vendor_flips_both(market_id, 5)
        mine = self.my_items(market_id)
        facts = {"scan": {"at": last[0]["observed_at"], "listings": last[0]["rows_accepted"], "source": last[0]["source"]}
                 if last else None,
                 "previous_scan_at": last[1]["observed_at"] if len(last) > 1 else None,
                 "live_items": len(items), "buy_signals": len(buys), "flip_opportunities": len(fl["opportunities"]),
                 "best_flip": {k: fl["opportunities"][0].get(k) for k in ("name", "expected_net_profit", "roi", "conf",
                                                                          "age", "basis", "flags", "data_as_of")}
                 if fl["opportunities"] else None,
                 "drops": [{"name": x["name"] or x["item_key"], "price": x["current"], "vs_30d_avg": x["deviation"]}
                           for x in drops],
                 "rises": [{"name": x["name"] or x["item_key"], "price": x["current"], "vs_30d_avg": x["deviation"]}
                           for x in rises],
                 "ah_to_vendor": [{"name": v["name"], "profit": v["profit"]} for v in vf["ah_to_vendor"][:3]],
                 "your_items_value": mine["total_value"], "your_items_change_7d": mine["change_7d"]}
        lines: list[str] = []
        trust: list[dict | None] = []             # trust[i]: the trust fields of lines[i] (P3-03), or None
        named: dict[int, list] = {}               # line index -> [{name, key}]: the items a line names (hover cards)

        def items_of(rows, key="item_key"):
            out = []
            for x in rows:
                k = x.get(key) if x.get(key) is not None else x.get("item_id")
                if x.get("name") and k is not None:
                    out.append({"name": x["name"], "key": str(k)})
            named[len(lines)] = out

        def tr(rows, basis="live", flags=()):
            """The weakest confidence and the oldest data among the rows a line rests on."""
            confs = [r.get("conf", r.get("confidence")) for r in rows if r.get("conf", r.get("confidence")) is not None]
            ats = [r.get("observed_at") for r in rows if r.get("observed_at")]
            return {"conf": round(min(confs), 3) if confs else None,
                    "age": max(0, (now - min(ats)) // 1000) if ats else None, "basis": basis, "flags": list(flags)}

        def words(t):
            bits = []
            if t.get("conf") is not None:
                bits.append(f"confidence {t['conf']:.2f}")
            if t.get("age") is not None:
                bits.append(f"data {t['age'] / 3600:.1f} h old")
            return f" ({', '.join(bits)})" if bits else ""
        if facts["scan"]:
            lines.append(f"Latest full scan {round((now - facts['scan']['at']) / 3_600_000, 1)} h ago: "
                         f"{facts['scan']['listings']:,} listings; {len(items)} items have live prices.")
            trust.append(None)                    # the line states its own age; nothing is recommended
        else:
            lines.append("No full scan of this house yet: open the Auction House with the addon to scan.")
            trust.append(None)
        if buys:
            t = tr(buys[:5])
            items_of(buys[:5])
            lines.append(f"{len(buys)} BUY signal(s): " + ", ".join(x.get("name") or x["item_key"] for x in buys[:5])
                         + words(t) + ".")
            trust.append(t)
        if facts["best_flip"]:
            b = facts["best_flip"]
            items_of(fl["opportunities"][:1])
            lines.append(f"Best flip: {b['name']} (expected +{format_copper(b['expected_net_profit'])}, ROI {b['roi']:.0%}"
                         + (f", confidence {b['conf']:.2f}" if b.get("conf") is not None else "")
                         + (f", data {b['age'] / 3600:.1f} h old" if b.get("age") is not None else "") + "; an estimate).")
            trust.append({"conf": b.get("conf"), "age": b.get("age"), "basis": b.get("basis"),
                          "flags": list(b.get("flags") or []) + ["estimate"]})
        if drops:
            t = tr(drops)
            items_of(drops)
            lines.append("Cheaper than usual: " + ", ".join(
                f"{d['name']} {format_copper(d['price'])} ({d['vs_30d_avg']:+.0%} vs 30-day avg)" for d in facts["drops"])
                + words(t) + ".")
            trust.append(t)
        if rises:
            t = tr(rises)
            items_of(rises)
            lines.append("Pricier than usual (sell?): " + ", ".join(
                f"{d['name']} {format_copper(d['price'])} ({d['vs_30d_avg']:+.0%})" for d in facts["rises"]) + words(t) + ".")
            trust.append(t)
        if facts["ah_to_vendor"]:
            t = tr(vf["ah_to_vendor"][:3])
            items_of(vf["ah_to_vendor"][:3])
            if t["age"] is None and vf.get("scan_at"):
                t["age"] = max(0, (now - vf["scan_at"]) // 1000)
            lines.append("Listed below vendor price: " + ", ".join(
                f"{v['name']} (+{format_copper(v['profit'])})" for v in facts["ah_to_vendor"]) + words(t) + ".")
            trust.append(t)
        if mine["total_value"]:
            ch = mine["change_7d"]
            lines.append(f"Your items are worth about {format_copper(mine['total_value'])} at today's prices (an estimate)"
                         + (f" ({ch:+.0%} over 7 days)." if ch is not None else "."))
            t = tr([x for x in mine["items"] if x.get("conf") is not None], basis="mixed", flags=["estimate"])
            t["age"] = None                       # bags are valued at many items' prices of different ages
            trust.append(t)
        self._briefing_event(now, facts, lines, trust, named)
        return {"lines": lines, "line_trust": trust, "line_items": [named.get(i, []) for i in range(len(lines))],
                "facts": facts, "generated_at": now, "method": "rules"}

    def _briefing_event(self, now: int, facts: dict, lines: list, trust: list, named: dict) -> None:
        """The nearest raid event with a playbook (eventplaybook.py): one line, labelled an estimate."""
        try:
            from ..eventplaybook import ESTIMATE, items_for, upcoming
            up = upcoming(self.repo, epoch_day(now))
            if not up:
                return
            rows = items_for(up["playbooks"], None, set(self.repo.vendor_buy_prices()))
            top = [r for r in rows if r["role"] == "consumable" and r.get("confidence") in ("high", "medium")
                   and r.get("demand") == "high"][:4]
            nm = self.names([str(r["item_id"]) for r in top])
            d = up["days"]
            when = f"in {d} day{'s' if d != 1 else ''}" if d > 0 else ("today" if d == 0 else f"started {-d} day{'s' if d != -1 else ''} ago")
            facts["upcoming_event"] = {"name": up["event"]["name"], "days_until": d, "playbooks": up["playbooks"],
                                       "watch": [nm.get(str(r["item_id"])) or r["name"] for r in top]}
            named[len(lines)] = [{"name": nm.get(str(r["item_id"])) or r["name"], "key": str(r["item_id"])} for r in top]
            lines.append(f"Upcoming: {up['event']['name']} {when}. Past raid releases put these in demand: "
                         + ", ".join(facts["upcoming_event"]["watch"])
                         + f" ({len(rows)} items with materials on the Events page; {ESTIMATE}).")
            trust.append({"conf": None, "age": None, "basis": "playbook", "flags": ["estimate"]})
        except Exception:  # noqa: BLE001 - the rest of the briefing stands without it
            import logging
            logging.getLogger("goldintel.services").warning("briefing: event line failed", exc_info=True)

    def overview(self, market_id: str | None) -> dict:
        led = self.ledger(30)
        # a character whose gold was never read adds nothing and is counted (GF-13): the total is then "at least";
        # with no balance read at all it is unknown (None), never 0
        read = [b for b in led["balances"] if b["copper"] is not None]
        gold_unknown = len(led["balances"]) - len(read)
        res: dict = {"market_id": market_id,
                     "total_gold": sum(b["copper"] for b in read) if read else None,
                     "total_gold_complete": bool(read) and gold_unknown == 0,
                     "gold_unknown": gold_unknown,
                     "total_gold_basis": ("no character's gold read yet" if not read else
                                          f"at least: gold not yet read on {gold_unknown} character(s)" if gold_unknown
                                          else "gold read on every character"),
                     "gold_observed_at": max((b["observed_at"] for b in read if b["observed_at"] is not None),
                                             default=None),
                     "daily_net": led["day"]["net"], "weekly_net": led["week"]["net"], "monthly_net": led["month"]["net"],
                     "best_farm": None, "best_craft": None, "best_flip": None, "alerts": [], "movers": [],
                     "profession_performance": []}
        if not market_id:
            return res
        res["alerts"] = check_alerts(self.repo, self.h, self.clock(), record=False)   # a page view never writes
        an = self.names({a["item_key"] for a in res["alerts"]})
        for a in res["alerts"]:
            a["name"] = an.get(a["item_key"])
        fr = self.farming(market_id)["rankings"]["highest_gph"]
        res["best_farm"] = fr[0] if fr else None
        try:
            cr = self.crafting(market_id)
            res["best_craft"] = cr["best_immediate"][0] if cr["best_immediate"] else None
            perf: dict[str, list] = {}
            for r in cr["all"]:
                if r["profit"] is not None:
                    perf.setdefault(r["profession"], []).append(r["profit"])
            res["profession_performance"] = [{"profession": p, "recipes": len(v), "median_profit": round(median(v)),
                                              "profitable": sum(1 for x in v if x > 0)} for p, v in perf.items()]
        except Exception as e:  # noqa: BLE001 - overview must render even if one panel fails
            res["errors"] = [f"crafting: {e}"]
        fl = self.flips(market_id, "balanced")
        res["best_flip"] = fl["opportunities"][0] if fl["opportunities"] else None
        if not fl["opportunities"] and fl.get("rejection_reasons"):
            res["best_flip_reason"] = fl["rejection_reasons"][0]["reason"]
        movers = [s for s in self.search_items(market_id, limit=200) if s["live"] and s["trend_7d"] is not None]
        movers.sort(key=lambda s: -abs(s["trend_7d"]))
        res["movers"] = movers[:10]
        try:
            cx = self.cross_ah(market_id)["opportunities"] if self.house_type(market_id) != "unknown" else []
            res["best_cross"] = cx[0] if cx else None
        except Exception as e:  # noqa: BLE001
            res["best_cross"] = None
            res.setdefault("errors", []).append(f"cross-AH: {e}")
        res["next_events"] = self.upcoming_events(3)
        return res

    def upcoming_events(self, n: int = 3) -> list[dict]:
        from ..events import next_occurrence
        today = epoch_day(self.clock())
        out = []
        for e in self.repo.query("SELECT * FROM content_event"):
            nxt = next_occurrence(dict(e), today)
            if nxt is not None:
                out.append({"event_id": e["event_id"], "name": e["name"], "day": nxt, "days_until": nxt - today,
                            "recurring": bool(e["recurs"])})
        return sorted(out, key=lambda x: x["day"])[:n]

    def content_events(self) -> list[dict]:
        return self.repo.query("SELECT * FROM content_event ORDER BY day")

    def add_content_event(self, name: str, day: int, categories: str, note: str | None, created_at: int,
                          recurs: str | None) -> int:
        cur = self.repo.conn.execute("INSERT INTO content_event (name, day, categories, note, source, created_at, recurs) "
                                     "VALUES (?,?,?,?,?,?,?)", (name, day, categories, note, "you", created_at, recurs))
        return int(cur.lastrowid or 0)

    def delete_content_event(self, event_id: int) -> None:
        """Your own events only: the built-in ones (with a key) stay."""
        self.repo.conn.execute("DELETE FROM content_event WHERE event_id=? AND key IS NULL", (event_id,))

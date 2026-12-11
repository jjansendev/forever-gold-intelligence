"""Missed deals: deals that appeared and disappeared while you weren't looking (docs/MISSED_DEALS.md).

Nothing new is stored. Deals are read from what the app already keeps:
  alerts    deal_alert (buy signals = flips, vendor flips both ways), with the strategy the Scorecard recorded for
            each BUY signal (signal_tag) and the last time the alert check still saw the deal (setting
            alerts.active.<key>). deal_alert keeps one row per deal key: a deal that came back later replaced its
            older episode, so only the newest episode of each key is here.
  board     the stored Opportunities board of the house (opportunity_snapshot; the `prebuilt|` rows are page caches
            and are skipped). Only the latest build per house is kept.
  replay    optional and heavy (one Flipping-page build per snapshot, ~8 s each on a real house): the flip engine
            (services.flips) run at every complete snapshot in the window, as it would have answered then. The
            only source that says at each snapshot whether a deal was still eligible.
A "sighting" is one of those saying "this deal was there at time t". Sightings of one deal (same buy house, item and
kind; a flip is one deal whichever strategy flagged it) are merged into EPISODES: an episode runs from its first
sighting until the deal is gone, and a later sighting belongs to a new episode only when the deal was gone in
between. So a deal seen at 12 snapshots, raised as an alert and on the board is one episode, counted once.

Gone = the first complete snapshot after the last sighting where
  - the listings it buys are gone: no units at or below its buy price (bought, cancelled or expired), or
  - the replay evaluated that snapshot and no longer lists it (price or estimate moved).
A snapshot that still has units at or below the buy price, and no replay verdict, extends the episode (still buyable
at the price then). Lifetime = first sighting to gone: an upper bound at snapshot resolution (the deal went some time
after the last snapshot that had it: lifetime_min_h).

Your looks: when you were "looking" is read from dashboard visits (setting visits.dashboard, written by
record_visit: proposed, see the docs), alerts you opened in the dashboard (deal_alert.seen_at), your addon scans
(ingest_batch source 'addon') and the AH openings the addon timed (action_time ah_open*). An episode is
  seen      a look fell between its first sighting and its last sighting (or you opened its own alert in time),
  missed    it is gone and no look fell between its first sighting and the snapshot that found it gone,
  unclear   your only look came after its last sighting but before it was found gone,
  live      not gone at the latest snapshot.
With no record of any look the payload says so: `missed` is null and the vanished deals are reported as such.

Estimated profit is the source's own estimate at the prices then (the flip engine's expected net profit after the AH
cut and deposits, the vendor flip's profit), an estimate, never a guarantee and never today's price.
"""
from __future__ import annotations

import json
from bisect import bisect_left, bisect_right
from collections import defaultdict
from statistics import median

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
VISITS_KEY = "visits.dashboard"
VISITS_MAX = 500
VISIT_COALESCE_MS = 10 * 60_000      # page loads within 10 minutes are one visit
MIN_EPISODES = 3                     # a strategy's lifetime median needs this many vanished deals
DEAL_KINDS = ("buy_signal", "flip", "vendor_flip")     # deal_alert kinds that are deals (not price alerts/undercuts)
BOARD_TRACKABLE = ("flip", "cross", "ah_vendor", "disenchant", "swing")   # rows that buy listings on an AH
FAMILY_LABEL = {"flip": "Flip", "ah_vendor": "AH → vendor", "vendor_ah": "Vendor → AH", "cross": "Neutral ⇄ Faction",
                "disenchant": "Disenchant", "swing": "Swing"}


# ── when you were looking ─────────────────────────────────────────────────────
def visit_due(repo, now: int) -> bool:
    """True when a visit at `now` would be recorded (none within VISIT_COALESCE_MS). A read: no lock needed."""
    v = repo.get_setting(VISITS_KEY) or []
    last = next((int(x) for x in reversed(v) if isinstance(x, (int, float))), None)
    return last is None or not 0 <= now - last < VISIT_COALESCE_MS


def record_visit(repo, now: int) -> bool:
    """Add a dashboard visit (ms) to the setting visits.dashboard (the newest VISITS_MAX, loads within 10 minutes
    coalesced). For the server to call when the dashboard loads. Returns True when a visit was added."""
    v = repo.get_setting(VISITS_KEY) or []
    v = [int(x) for x in v if isinstance(x, (int, float))]
    if v and 0 <= now - v[-1] < VISIT_COALESCE_MS:
        return False
    v.append(int(now))
    repo.set_setting(VISITS_KEY, v[-VISITS_MAX:])
    return True


def _table(repo, name: str) -> bool:
    return bool(repo.one("SELECT 1 x FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def look_times(repo, t0: int, t1: int, visits: list[int] | None = None) -> dict:
    """Every recorded moment you were looking, t0..t1: {"times": sorted ms, "sources": {name: count}, "known": bool}."""
    src: dict[str, list[int]] = {}
    if visits is not None:
        src["given"] = [int(x) for x in visits]
    stored = repo.get_setting(VISITS_KEY) or []
    src["dashboard_visits"] = [int(x) for x in stored if isinstance(x, (int, float))]
    src["alerts_opened"] = [r["seen_at"] for r in repo.query(
        "SELECT DISTINCT seen_at FROM deal_alert WHERE seen_at IS NOT NULL AND seen_at BETWEEN ? AND ?", (t0, t1))]
    src["addon_scans"] = [r["observed_at"] for r in repo.query(
        "SELECT DISTINCT observed_at FROM ingest_batch WHERE source='addon' AND observed_at BETWEEN ? AND ?", (t0, t1))]
    if _table(repo, "action_time"):
        src["ah_opened"] = [r["started_at"] for r in repo.query(
            "SELECT started_at FROM action_time WHERE action LIKE 'ah_open%' AND started_at BETWEEN ? AND ?", (t0, t1))]
    times = sorted({t for xs in src.values() for t in xs if t0 <= t <= t1})
    return {"times": times, "sources": {k: sum(1 for t in v if t0 <= t <= t1) for k, v in src.items()},
            "known": bool(times)}


# ── snapshots and listings ────────────────────────────────────────────────────
def snapshot_times(repo, market_id: str, t0: int, t1: int) -> list[int]:
    """Complete snapshots of the house, t0..t1: times with a complete batch of scope 'all', or both halves of a
    Blizzard snapshot (items and commodities) at the same time."""
    scopes: dict[int, set] = defaultdict(set)
    for r in repo.query("SELECT observed_at, scope FROM ingest_batch WHERE market_id=? AND complete=1 "
                        "AND observed_at BETWEEN ? AND ?", (market_id, t0, t1)):
        scopes[r["observed_at"]].add(r["scope"])
    return sorted(t for t, s in scopes.items() if "all" in s or {"items", "commodities"} <= s)


class _Book:
    """Units at or below a price, per snapshot, for the items being tracked (one indexed read per item)."""

    def __init__(self, repo, market_id: str, t0: int, t1: int) -> None:
        self.repo, self.market_id, self.t0, self.t1 = repo, market_id, t0, t1
        self._items: dict[str, dict[int, list[tuple[float, int]]]] = {}

    def _load(self, item_key: str) -> dict[int, list[tuple[float, int]]]:
        got = self._items.get(item_key)
        if got is None:
            from ..models import exact_unit
            got = defaultdict(list)
            for r in self.repo.query("SELECT observed_at, unit_buyout, stack_buyout, quantity FROM auction_observation "
                                     "WHERE market_id=? AND item_key=? AND observed_at BETWEEN ? AND ?",
                                     (self.market_id, item_key, self.t0, self.t1)):
                u = exact_unit(r["unit_buyout"], r["stack_buyout"], r["quantity"])
                if u:
                    got[r["observed_at"]].append((u, r["quantity"]))
            self._items[item_key] = got
        return got

    def units_at_or_below(self, item_key: str, at: int, price: float) -> int:
        return sum(q for u, q in self._load(item_key).get(at, []) if u <= price + 1e-9)


# ── sightings ─────────────────────────────────────────────────────────────────
def _sighting(source: str, family: str, market_id: str, item_key: str, at: int, *, strategy: str | None = None,
              name: str | None = None, buy_max: float | None = None, qty: float | None = None,
              profit: int | None = None, profit_unit: int | None = None, profit_basis: str | None = None,
              seen_at: int | None = None, alert_key: str | None = None) -> dict:
    return {"source": source, "family": family, "market_id": market_id, "item_key": str(item_key), "at": int(at),
            "strategy": strategy, "name": name, "buy_max": buy_max, "qty": qty, "profit": profit,
            "profit_unit": profit_unit, "profit_basis": profit_basis, "seen_at": seen_at, "alert_key": alert_key}


def sightings_from_alerts(repo, market_id: str, t0: int, t1: int) -> list[dict]:
    """deal_alert rows (deals only) created t0..t1, plus the last time the alert check still saw each one."""
    tags: dict = {}
    if _table(repo, "signal_tag"):
        tags = {(r["alert_key"], r["created_at"]): r["strategy"] for r in repo.query(
            "SELECT alert_key, created_at, strategy FROM signal_tag WHERE created_at BETWEEN ? AND ?", (t0, t1))}
    out = []
    for r in repo.query(f"SELECT * FROM deal_alert WHERE kind IN ({','.join('?' * len(DEAL_KINDS))}) AND market_id=? "
                        "AND created_at BETWEEN ? AND ? ORDER BY created_at", (*DEAL_KINDS, market_id, t0, t1)):
        key, item = r["alert_key"], r["item_key"]
        if not item:
            continue
        common = {"seen_at": r["seen_at"], "alert_key": key}
        if r["kind"] in ("buy_signal", "flip"):
            # a BUY signal's value is the price it announced (the market value then), not a profit
            # its value is the market value it announced, not the deal's buy-below price: no price limit, so the
            # listings-gone check doesn't stretch the deal's life over the whole sub-market-value book (0.25.0 M3)
            s = _sighting("alert", "flip", market_id, item, r["created_at"], buy_max=None,
                          strategy=tags.get((key, r["created_at"])), profit=None,
                          profit_basis="the alert stored the price, not the profit", **common)
        elif key.startswith("tovendor:"):
            parts = key.split(":")
            cheapest = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else None
            s = _sighting("alert", "ah_vendor", market_id, item, r["created_at"], buy_max=cheapest,
                          profit=r["value"], profit_basis="vendor flip profit at the prices then", **common)
        elif key.startswith("fromvendor:"):
            s = _sighting("alert", "vendor_ah", market_id, item, r["created_at"], profit=None, profit_unit=r["value"],
                          profit_basis="profit per unit after the cut at the prices then (the quantity was not stored)",
                          **common)
        else:
            continue
        out.append(s)
        last = repo.get_setting(f"alerts.active.{key}")
        if isinstance(last, (int, float)) and last > r["created_at"]:
            out.append({**s, "at": int(last), "source": "alert_active", "seen_at": None})
    return out


def sightings_from_board(repo, market_id: str, t0: int, t1: int) -> list[dict]:
    """The stored Opportunities board of this house (not the prebuilt page caches): one sighting per row that buys
    on an auction house (crafts and shuffles have no single listing to follow)."""
    r = repo.one("SELECT built_at, body FROM opportunity_snapshot WHERE market_id=?", (market_id,))
    if not r or not (t0 <= r["built_at"] <= t1):
        return []
    try:
        body = json.loads(r["body"])
    except ValueError:
        return []
    out = []
    for row in body.get("rows") or []:
        kind = row.get("kind")
        cart = row.get("cart") or {}
        if kind == "vendor_ah":
            out.append(_sighting("board", "vendor_ah", market_id, row.get("item_key"), r["built_at"],
                                 name=row.get("name"), qty=row.get("qty"), profit=row.get("profit"),
                                 profit_basis="board: expected net profit at the prices then"))
            continue
        if kind not in BOARD_TRACKABLE or not row.get("item_key"):
            continue
        buy_house = row.get("buy_at") or market_id
        out.append(_sighting("board", kind, buy_house, str(row["item_key"]).split(":")[0], r["built_at"],
                             name=row.get("name"), buy_max=cart.get("max"), qty=row.get("qty"),
                             profit=row.get("profit"), profit_basis="board: expected net profit at the prices then"))
    return out


def sightings_from_replay(svc, market_id: str, times: list[int], strategies: tuple[str, ...] | None = None
                          ) -> tuple[list[dict], dict[int, set]]:
    """The flip engine (services.flips) at each snapshot time, as it would have answered then: (sightings,
    {time: item keys it listed}). Heavy: one Flipping-page build per time and strategy."""
    from . import Services
    from ..flipping.engine import saved_strategy
    strategies = strategies or (saved_strategy(svc.repo),)
    out: list[dict] = []
    listed: dict[int, set] = {}
    for t in times:
        s2 = Services(svc.repo, clock=lambda t=t: t + 1000)
        keys: set = set()
        for st in strategies:
            for o in s2.flips(market_id, st).get("opportunities", []):
                if o.get("demoted"):
                    continue
                keys.add(o["item_key"])
                out.append(_sighting("replay", "flip", market_id, o["item_key"], t, strategy=st, name=o.get("name"),
                                     buy_max=o.get("buy_below"), qty=o.get("units_available"),
                                     profit=o.get("expected_net_profit"),
                                     profit_basis="flip engine: expected net profit after the AH cut at the prices then"))
        listed[t] = keys
    return out, listed


# ── episodes ──────────────────────────────────────────────────────────────────
def build_episodes(sightings: list[dict], snaps: dict[str, list[int]], units_fn, evaluated: dict | None = None
                   ) -> list[dict]:
    """Merge sightings into episodes (one per deal and appearance; see the module docstring).
    snaps: {buy house: sorted complete snapshot times}. units_fn(house, item, t, price) -> units at or below price.
    evaluated: {(house, family): {time: item keys listed}} where a source re-evaluated every snapshot (replay)."""
    evaluated = evaluated or {}
    by: dict[tuple, list[dict]] = defaultdict(list)
    for s in sightings:
        by[(s["market_id"], s["item_key"], s["family"])].append(s)
    out: list[dict] = []
    for (house, item, fam), ss in by.items():
        ss.sort(key=lambda s: (s["at"], s["source"]))
        times = snaps.get(house, [])
        ev = evaluated.get((house, fam), {})

        def gone_after(ep: dict) -> tuple[int | None, str]:
            """(time found gone, why) or (None, "live" | "unknown")."""
            price = ep["buy_max"]
            for t in times[bisect_right(times, ep["last_alive"]):]:
                listed_gone = price is not None and units_fn(house, item, t, price) <= 0
                not_listed = t in ev and item not in ev[t]
                if listed_gone:
                    return t, "listings gone (bought, cancelled or expired)"
                if not_listed:
                    return t, "no longer eligible (the price or the estimate moved)"
                if price is None and t not in ev:
                    return None, "unknown"          # nothing to tell either way
                ep["last_alive"] = t                # still buyable at the price then / still listed by the engine
            return None, ("live" if times and ep["last_alive"] >= times[-1] else "unknown")

        ep: dict | None = None
        for s in ss:
            if ep is not None:
                g, why = gone_after(ep)
                # another source that still saw it on the very snapshot the replay no longer lists it: the positive
                # sighting wins (same data, two verdicts): no new episode for one deal
                same_data = (g is not None and why.startswith("no longer eligible")
                             and times[bisect_right(times, s["at"]) - 1] == g)
                if g is None or s["at"] < g or same_data:
                    _merge(ep, s)
                    continue
                ep.update(gone_at=g, gone_reason=why, state="gone")
                out.append(ep)
            ep = _new_episode(s)
        if ep is not None:
            g, why = gone_after(ep)
            ep.update(gone_at=g, gone_reason=why if g is not None else None, state=why if g is None else "gone")
            out.append(ep)
    for e in out:
        e["lifetime_h"] = None if e["gone_at"] is None else round((e["gone_at"] - e["first_seen"]) / HOUR_MS, 2)
        e["lifetime_min_h"] = round((e["last_alive"] - e["first_seen"]) / HOUR_MS, 2)
    return out


def _new_episode(s: dict) -> dict:
    return {"market_id": s["market_id"], "item_key": s["item_key"], "family": s["family"], "name": s["name"],
            "strategy": s["strategy"], "strategies": sorted({s["strategy"]} - {None}), "sources": [s["source"]],
            "first_seen": s["at"], "last_alive": s["at"], "sightings": 1, "buy_max": s["buy_max"], "qty": s["qty"],
            "profit": s["profit"], "profit_unit": s["profit_unit"], "profit_basis": s["profit_basis"],
            "alert_seen_at": s["seen_at"], "gone_at": None, "gone_reason": None}


def _merge(ep: dict, s: dict) -> None:
    ep["last_alive"] = max(ep["last_alive"], s["at"])
    ep["sightings"] += 1
    if s["source"] not in ep["sources"]:
        ep["sources"].append(s["source"])
    if s["strategy"] and s["strategy"] not in ep["strategies"]:
        ep["strategies"].append(s["strategy"])
    ep["strategy"] = ep["strategy"] or s["strategy"]
    ep["name"] = ep["name"] or s["name"]
    # the estimate at the first sighting that had one (the prices then); a price limit likewise
    if s["buy_max"] is not None and ep["buy_max"] is not None and s["buy_max"] < ep["buy_max"]:
        ep["buy_max"] = s["buy_max"]          # the tightest price limit any sighting gave (a deal is alive below it)
    for k in ("profit", "profit_unit", "buy_max", "qty"):
        if ep[k] is None and s[k] is not None:
            ep[k] = s[k]
            if k == "profit":
                ep["profit_basis"] = s["profit_basis"]
    if s["seen_at"] is not None:
        ep["alert_seen_at"] = s["seen_at"] if ep["alert_seen_at"] is None else min(ep["alert_seen_at"], s["seen_at"])


def classify(ep: dict, looks: list[int], known: bool) -> str:
    """live | unknown | seen | unclear | missed | vanished (gone, but no record of your looks at all).
    live: still there at the latest snapshot; unknown: no later evidence either way (e.g. snapshots pruned)."""
    a, z, g = ep["first_seen"], ep["last_alive"], ep["gone_at"]
    if g is None:
        return "live" if ep.get("state") == "live" else "unknown"
    sa = ep.get("alert_seen_at")
    if sa is not None and a <= sa <= z:
        return "seen"
    if not known:
        return "vanished"
    if bisect_right(looks, z) > bisect_left(looks, a):
        return "seen"
    if bisect_left(looks, g) > bisect_right(looks, z):
        return "unclear"
    return "missed"


def strategy_label(ep: dict) -> str:
    base = FAMILY_LABEL.get(ep["family"], ep["family"])
    return f"{base} ({ep['strategy']})" if ep["family"] == "flip" and ep.get("strategy") else base


def summarise(episodes: list[dict], looks: dict) -> list[dict]:
    """Per strategy: deals, vanished, missed (count and estimated profit at the prices then), lifetimes."""
    by: dict[str, list[dict]] = defaultdict(list)
    for e in episodes:
        by[strategy_label(e)].append(e)
    rows = []
    for label, es in by.items():
        gone = [e for e in es if e["gone_at"] is not None]
        missed = [e for e in es if e["status"] == "missed"] if looks["known"] else None
        life = sorted(e["lifetime_h"] for e in gone)

        def prof(xs):
            known_p = [e["profit"] for e in xs if e["profit"] is not None]
            return {"sum": sum(known_p) if known_p else None, "known": len(known_p), "unknown": len(xs) - len(known_p)}
        rows.append({
            "strategy": label, "deals": len(es), "live": sum(1 for e in es if e["status"] == "live"),
            "unknown": sum(1 for e in es if e["status"] == "unknown"),
            "seen": sum(1 for e in es if e["status"] == "seen"), "unclear": sum(1 for e in es if e["status"] == "unclear"),
            "vanished": len(gone), "vanished_profit": prof(gone),
            "missed": None if missed is None else len(missed), "missed_profit": None if missed is None else prof(missed),
            "median_lifetime_h": round(median(life), 2) if len(life) >= MIN_EPISODES else None,
            "fastest_lifetime_h": life[0] if life else None,
            "lifetimes_measured": len(life),
            "evidence": "estimate", "conf": round(min(0.85, len(life) / (len(life) + 2)), 3) if life else None})
    rows.sort(key=lambda r: (r["median_lifetime_h"] is None, r["median_lifetime_h"] or 0, -r["deals"]))
    return rows


# ── the report ────────────────────────────────────────────────────────────────
def missed_deals(svc, market_id: str | None = None, *, days: int = 7, now: int | None = None,
                 visits: list[int] | None = None, replay: bool = False, strategies: tuple[str, ...] | None = None,
                 limit: int = 200) -> dict:
    """The missed-deals report for one house over the last `days` days (see the module docstring). replay=True also
    runs the flip engine at every snapshot (slow: for a background job or a one-off check, not a page request)."""
    now = int(now if now is not None else svc.clock())
    market_id = market_id or svc.default_market()
    days = max(1, min(30, int(days)))
    t0 = now - days * DAY_MS
    base = {"market_id": market_id, "days": days, "from": t0, "to": now, "generated_at": now,
            "caveat": "Estimated profit at the prices when each deal was seen, not today's; estimates, never "
                      "guaranteed. Lifetimes are measured to the next complete snapshot (an upper bound)."}
    if not market_id:
        return {**base, "status": "no_data", "note": "no house with data yet", "strategies": [], "deals": []}
    repo = svc.repo
    sightings = sightings_from_alerts(repo, market_id, t0, now) + sightings_from_board(repo, market_id, t0, now)
    houses = {market_id} | {s["market_id"] for s in sightings}
    snaps = {h: snapshot_times(repo, h, t0, now + 1) for h in houses}
    evaluated: dict = {}
    if replay:
        rs, listed = sightings_from_replay(svc, market_id, snaps[market_id], strategies)
        sightings += rs
        evaluated[(market_id, "flip")] = listed
    books = {h: _Book(repo, h, t0, now + 1) for h in houses}
    eps = build_episodes(sightings, snaps, lambda h, k, t, p: books[h].units_at_or_below(k, t, p), evaluated)
    looks = look_times(repo, t0, now, visits)
    for e in eps:
        e["status"] = classify(e, looks["times"], looks["known"])
        e["strategy_label"] = strategy_label(e)
    eps.sort(key=lambda e: e["first_seen"], reverse=True)
    rows = summarise(eps, looks)
    fastest = [r for r in rows if r["median_lifetime_h"] is not None]
    latest = snaps[market_id][-1] if snaps[market_id] else None
    status = "ok" if eps else "no_deals"
    from ..trust_rows import snapshot_trust
    return {**base, "status": status,
            "note": None if eps else "no deals recorded in this window (alerts, the board, or a replay)",
            "sources": {"alerts": sum(1 for s in sightings if s["source"] == "alert"),
                        "board": sum(1 for s in sightings if s["source"] == "board"),
                        "replay": sum(1 for s in sightings if s["source"] == "replay"), "replayed": bool(replay)},
            "snapshots": len(snaps[market_id]), "latest_snapshot": latest,
            "looks": {"known": looks["known"], "count": len(looks["times"]), "sources": looks["sources"],
                      "note": None if looks["known"] else
                      "no record of when you looked (dashboard visits, opened alerts, addon scans, AH openings): "
                      "deals that vanished are listed as vanished, not as missed"},
            "totals": {"deals": len(eps), "vanished": sum(1 for e in eps if e["gone_at"] is not None),
                       "missed": sum(1 for e in eps if e["status"] == "missed") if looks["known"] else None,
                       "missed_profit": (sum(e["profit"] for e in eps if e["status"] == "missed" and e["profit"] is not None)
                                         if looks["known"] else None)},
            "strategies": rows,
            "fastest": [{"strategy": r["strategy"], "median_lifetime_h": r["median_lifetime_h"],
                         "check_every_h": r["median_lifetime_h"], "lifetimes_measured": r["lifetimes_measured"]}
                        for r in fastest],
            "deals": eps[:max(1, int(limit))],
            **snapshot_trust(None, latest, now, basis="missed_deals", stale_after_s=2 * 86_400)}

"""Service facade used by the HTTP API and the AI advisor. Every function returns plain JSON-able
data with provenance (observed_at / source / confidence / assumptions)."""
from __future__ import annotations

import json
from .money import format_copper
import re
import threading
import time
from statistics import median
from typing import cast

from .crafting.leveling import SkillBands
from .crafting.ranking import rank
from .crafting.valuation import (BuyQuoteProvider, Cheapest, CraftedCost, CurrentMarketProvider, FirstAvailable,
                                 HistoricalProvider, SellQuoteProvider, UserCostProvider, VendorProvider)
from .db.repository import SQLiteRepository, now_ms
from .farming.engine import rankings as farm_rankings, session_gph
from .config import FEES   # the one fee model (config.py); services.FEES stays importable
from .fees import cut_rate
from .flipping.engine import STRATEGIES, CapitalRules, allocate, check_alerts, evaluate_flip, signal_for
from .ledger import ledger
from .market.analysis import depth_costs, analyse_item, current_listings
from .market.history import DAY_MS, MIN_MEDIAN_DAYS, HistoryService, epoch_day
from .market.quote import TrustModel, combine as combine_quotes
from .trust_rows import farm_trust
from .models import split_item_key

AH_TO_VENDOR_MIN_C = 50          # AH -> vendor: at least this many copper a unit ...
AH_TO_VENDOR_MIN_ROI = 0.05      # ... or this return on the price (GI-045)
# Standard trade-supply vendor items (thread, vials, flux, rods, dyes, spices...): when the addon hasn't
# seen a vendor sell one yet, the planner uses the client's vendor price for it.
TRADE_SUPPLIES = {2320, 2321, 4291, 8343, 14341, 3371, 3372, 8925, 18256, 2880, 3466, 6217, 4470, 4289, 2324,
                  2604, 2605, 2325, 4340, 4341, 4342, 6260, 6261, 10290, 2678, 2692, 3713, 159, 1179, 2665,
                  4399, 4400, 10647, 10648, 11291, 3857, 17194, 17196, 2596, 1645, 8766, 6530}
# Rogue poison reagents: sold by poison suppliers (Dust of Decay, Essence of Pain, Deathweed, Essence of
# Agony, Dust of Deterioration). Rarely on the AH, so without the vendor price Poisons couldn't be
# planned at all (every recipe "no price" -> blocked at 1). Priced at the client's vendor price.
POISON_SUPPLIES = {2928, 2930, 5173, 8923, 8924}


_DEMAND_RANK = {"unknown": -1, "none seen": 0, "low": 1, "medium": 2, "high": 3}


def _passes(o: dict, f: dict) -> bool:
    """The Neutral/Faction page filters, applied server-side so the capital plan uses the same rows."""
    d = f.get("dir") or "both"
    if d != "both" and (d == "neutral_to_faction") != o["direction"].startswith("neutral"):
        return False
    if f.get("min_profit") and o["profit"] < int(f["min_profit"]):
        return False
    qf = f.get("quest") or "any"
    if qf != "any":
        from .sources.questdb import favours
        if not o.get("quest") or (qf == "side" and not favours(o["quest"], o["direction"].split(" -> ")[1])):
            return False
    need = {"any": -2, "known": 0, "low": 1, "medium": 2, "high": 3}.get(f.get("demand") or "any", -2)
    return _DEMAND_RANK.get((o.get("sell_demand") or {}).get("level") or "unknown", -1) >= need


_CROSS_MEMO: dict = {}          # the last Neutral/Faction evaluation (see Services.cross_ah)



# ── shared results of the heavy page builders ──────────────────────────────────────────────────────
# Overview and Briefing are built from Crafting, Neutral ⇄ Faction, Flipping, movers and Farming; the
# warmer and the pages build the same things. Each result is kept until new price data lands
# (a new non-auctionhouse.fyi batch or rollup, as the page cache and analysis.data_token count it: GB-111) or
# you change something (SETTINGS_EPOCH, bumped by the server on every save), so one build serves all of
# them instead of each rebuilding (Overview: ~22 s -> a few seconds).
#
# The key is the call's bound signature with defaults applied and dicts/sets/lists frozen (GB-184), so
# flips(m), flips(m, "balanced") and flips(m, "balanced", short_history=None) are one entry, and the
# Crafting page's call (user_costs dict, exclude/prefer sets) is memoised too.
#
# A result is kept and handed out AS IS, never copied (GI-107: two deep copies per computed result and one
# per hit cost more than some builds): every caller treats it as read-only and copies what it changes
# (test_memo_shared.py checks every route with memo_audit()). A caller that must change a result takes
# its own copy (copy.deepcopy, or a shallow {**d} of the level it changes).
import functools as _functools
import hashlib as _hashlib
import inspect as _inspect
import pickle as _pickle
from collections import OrderedDict as _OrderedDict

SETTINGS_EPOCH = [0]
MEMO_ENABLED = [False]                 # switched on by the running app (api.server.serve), off in tests
MEMO_AUDIT = [False]                   # tests: remember a digest of every kept result (memo_audit)
_MEMO: "_OrderedDict" = _OrderedDict()
_MEMO_LOCK = threading.Lock()
_MEMO_TTL_S = 15 * 60
_MEMO_MAX = 48
_MEMO_MAX_BYTES = 64 * 1024 * 1024          # estimated size of everything memoised (GI-051)
_MEMO_ITEM_MAX_BYTES = 16 * 1024 * 1024     # a bigger result is returned, not kept
_MEMO_SIZES: dict = {}
_MEMO_DIGESTS: dict = {}


def bump_settings_epoch() -> None:
    SETTINGS_EPOCH[0] += 1
    with _MEMO_LOCK:
        _MEMO.clear()
        _MEMO_SIZES.clear()
        _MEMO_DIGESTS.clear()
        _CROSS_MEMO.clear()                  # GB-192: the Neutral/Faction evaluation follows your settings too


def _digest(o) -> str:
    return _hashlib.sha256(_pickle.dumps(o, _pickle.HIGHEST_PROTOCOL)).hexdigest()


def memo_audit() -> list:
    """Memo keys whose kept result changed since it was stored (a caller mutated a shared result).
    Only with MEMO_AUDIT on (tests)."""
    with _MEMO_LOCK:
        items = [(k, v[1]) for k, v in _MEMO.items() if k in _MEMO_DIGESTS]
    return [k for k, v in items if _digest(v) != _MEMO_DIGESTS.get(k)]


def _freeze(v):
    """A hashable stand-in for an argument value (GB-184): equal values give equal keys."""
    if isinstance(v, dict):
        return ("d", tuple(sorted(((_freeze(k), _freeze(x)) for k, x in v.items()), key=repr)))
    if isinstance(v, (set, frozenset)):
        return ("s", tuple(sorted((_freeze(x) for x in v), key=repr)))
    if isinstance(v, list):
        return ("l", tuple(_freeze(x) for x in v))
    if isinstance(v, tuple):
        return ("t", tuple(_freeze(x) for x in v))
    hash(v)                                   # anything else must be hashable as it is (TypeError: not memoised)
    return v


def _memo_key(fn, sig, self, args, kwargs):
    b = sig.bind(self, *args, **kwargs)
    b.apply_defaults()
    bound = tuple((k, _freeze(v)) for k, v in list(b.arguments.items())[1:])
    r = self.repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                      "(SELECT value FROM user_setting WHERE key='rollup_version') v")
    key = (fn.__name__, getattr(self.repo, "cache_id", id(self.repo)), bound,
           (r["b"], r["v"]) if r else None, SETTINGS_EPOCH[0])
    hash(key)
    return key


def _shared(fn):
    sig = _inspect.signature(fn)

    @_functools.wraps(fn)
    def wrap(self, *args, **kwargs):
        if not MEMO_ENABLED[0]:
            return fn(self, *args, **kwargs)
        try:
            key = _memo_key(fn, sig, self, args, kwargs)
        except TypeError:                       # unhashable argument or a call that doesn't bind: just compute
            return fn(self, *args, **kwargs)
        now = time.monotonic()
        with _MEMO_LOCK:
            hit = _MEMO.get(key)
            if hit and now - hit[0] < _MEMO_TTL_S:
                _MEMO.move_to_end(key)
                return hit[1]
        out = fn(self, *args, **kwargs)
        from .memsize import approx_size
        size = approx_size(out)
        if size > _MEMO_ITEM_MAX_BYTES:
            return out
        digest = _digest(out) if MEMO_AUDIT[0] else None
        with _MEMO_LOCK:
            _MEMO[key] = (now, out)
            _MEMO.move_to_end(key)
            _MEMO_SIZES[key] = size
            if digest is not None:
                _MEMO_DIGESTS[key] = digest
            total = sum(_MEMO_SIZES.get(k, 0) for k in _MEMO)
            while len(_MEMO) > 1 and (len(_MEMO) > _MEMO_MAX or total > _MEMO_MAX_BYTES):
                old, _ = _MEMO.popitem(last=False)          # least recently used first
                total -= _MEMO_SIZES.pop(old, 0)
                _MEMO_DIGESTS.pop(old, None)
        return out
    return wrap

CATALOG_SOURCE = "catalog:recipes.json"      # a recipe from the shared data repo's recipe database


class Services:
    def __init__(self, repo: SQLiteRepository, clock=now_ms) -> None:
        self.repo, self.h, self.clock = repo, HistoryService(repo), clock

    # ── helpers ─────────────────────────────────────────────────────────────
    def default_market(self) -> str | None:
        m = self.repo.get_setting("default_market")
        if m and self.repo.get_market(m):
            return m
        # the house with the most data. Counted from the import log, not the observation table:
        # COUNT(*) over millions of listings took ~45 s and ran on every page load.
        r = self.repo.one(
            """SELECT b.market_id, SUM(b.rows_accepted) n FROM ingest_batch b JOIN market m USING (market_id)
               GROUP BY b.market_id ORDER BY m.provisional ASC, n DESC LIMIT 1""")
        if r is None:
            r = self.repo.one("""SELECT o.market_id FROM auction_observation o JOIN market m USING (market_id)
                                 ORDER BY m.provisional ASC LIMIT 1""")
        return r["market_id"] if r else None

    def house_type(self, market_id: str) -> str:
        m = self.repo.get_market(market_id)
        return m.house_type if m else "unknown"

    def names(self, keys) -> dict[str, str | None]:
        ids = {split_item_key(k)[0] for k in keys}
        info = self.repo.items(ids)
        missing = [i for i in ids if not (info.get(i) or {}).get("name")]
        cat: dict = {}
        for j in range(0, len(missing), 500):        # Forever's own item data (recipe database download)
            chunk = missing[j:j + 500]
            cat.update({r["item_id"]: r["name"] for r in self.repo.query(
                f"SELECT item_id, name FROM catalog_item WHERE item_id IN ({','.join('?' * len(chunk))})", chunk)})
        return {k: (info.get(split_item_key(k)[0]) or {}).get("name") or cat.get(split_item_key(k)[0]) for k in keys}

    def item_meta(self, item_id: int) -> dict:
        return self.repo.items([item_id]).get(item_id) or {}

    # ── maintenance ─────────────────────────────────────────────────────────
    def refresh_rollups(self, since_ms: int | None = None, *, batch_ids: list[int] | None = None,
                        include_provisional: bool = False) -> int:
        """Recompute daily aggregates. With batch_ids, only the (market, item, day) cells those batches
        touched (cheap; used after every import). Provisional Blizzard houses are skipped unless asked:
        nothing reads their rollups until they are matched to one of your markets."""
        prov = "" if include_provisional else \
            " AND market_id NOT IN (SELECT market_id FROM market WHERE provisional=1)"
        if batch_ids is not None:
            if not batch_ids:
                return 0
            rows = []
            for i in range(0, len(batch_ids), 500):
                chunk = batch_ids[i:i + 500]
                rows += self.repo.query(
                    f"SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                    f"WHERE batch_id IN ({','.join('?' * len(chunk))}){prov}", (DAY_MS, *chunk))
        else:
            since = since_ms if since_ms is not None else self.clock() - 2 * DAY_MS
            rows = self.repo.query("SELECT DISTINCT market_id, item_key, observed_at / ? AS day FROM auction_observation "
                                   f"WHERE observed_at >= ?{prov}", (DAY_MS, since))
        # Commit in short slices: other jobs (your addon import above all) get a turn to write in
        # between instead of waiting for the whole rebuild, which can take minutes after a catch-up.
        # In the writer queue (writer.py) as one background job that hands its turn to a waiting user
        # save after each slice: a save waits for at most one slice, not for the whole rebuild.
        from .writer import WRITER, background
        last = time.monotonic()
        self.repo.pd_batch = True                      # no disk sync per row: commit every 0.25 s
        try:
            with background("rollups", conn=self.repo.conn):
                for r in rows:
                    self.h.rollup_day(r["market_id"], r["item_key"], int(r["day"]))
                    if time.monotonic() - last > 0.25:
                        self.repo.commit()
                        WRITER.handoff(self.repo.conn)
                        last = time.monotonic()
                self.repo.commit()
        finally:
            self.repo.pd_batch = False
        self.repo.commit()
        if rows:
            self.repo.set_setting("rollup_version", self.clock())   # cheap change marker for /api/version
        return len(rows)

    # ── status ──────────────────────────────────────────────────────────────
    def _observations_imported(self) -> int:
        """Listings imported, ever: the import log's counts plus those of the batches maintenance removed from
        it (GB-099)."""
        n = self.repo.one("SELECT IFNULL(SUM(rows_accepted),0) n FROM ingest_batch")["n"]
        return int(n) + int((self.repo.get_setting("ingest_log.pruned") or {}).get("rows_accepted") or 0)

    def status(self, full: bool = True) -> dict:
        """full=False: what every page needs (markets, freshness, counts), kept small and quick.
        full=True adds the Settings page's details (diagnostics, data quality, house matching...)."""
        q = self.repo.one
        last_batches = self.repo.query("SELECT market_id, source, scope, MAX(observed_at) at, COUNT(*) batches "
                                       "FROM ingest_batch GROUP BY market_id, source, scope ORDER BY at DESC")
        if not full:
            return {
                "now": self.clock(),
                "counts": {"observations": self._observations_imported(),
                           "recipes": q("SELECT COUNT(*) n FROM recipe")["n"],
                           "characters": q("SELECT COUNT(*) n FROM character")["n"]},
                "attribution": {"everloot": bool(self.repo.get_setting("attribution.everloot"))},
                "markets": [m for m in self.repo.query("SELECT * FROM market ORDER BY provisional, market_id")],
                "default_market": self.default_market(),
                "sources": [{"market_id": r["market_id"], "source": r["source"], "at": r["at"]} for r in last_batches],
                "last_addon_import": self.repo.get_setting("last_addon_import"),
                "sample_data": bool(self.repo.get_setting("sample_data", False)),
            }
        return {
            "now": self.clock(),
            "counts": {
                "observations": self._observations_imported(),  # cheap; COUNT(*) scans millions
                "items": q("SELECT COUNT(*) n FROM item")["n"],
                "recipes": q("SELECT COUNT(*) n FROM recipe")["n"],
                "characters": q("SELECT COUNT(*) n FROM character")["n"],
                "transactions": q("SELECT COUNT(*) n FROM gold_transaction")["n"],
                "sessions": q("SELECT COUNT(*) n FROM farming_session")["n"],
            },
            "markets": [m for m in self.repo.query("SELECT * FROM market ORDER BY provisional, market_id")],
            "house_match": self.repo.get_setting("house_match"),
            "default_market": self.default_market(),
            "sources": last_batches,
            "diagnostics": self.repo.query("SELECT * FROM addon_diagnostic ORDER BY check_name"),
            "quality_issues": self.repo.query("SELECT kind, COUNT(*) n FROM data_quality_issue GROUP BY kind"),
            # rows imports refused in the last 7 days, by reason (ingest_rejection was write-only, GB-099)
            "recent_rejections": self.repo.query(
                """SELECT r.reason, COUNT(*) n, MAX(b.observed_at) last_at FROM ingest_rejection r
                   JOIN ingest_batch b ON b.batch_id = r.batch_id WHERE b.observed_at >= ?
                   GROUP BY r.reason ORDER BY n DESC LIMIT 10""", (self.clock() - 7 * 86_400_000,)),
            "attribution": {"everloot": self.repo.get_setting("attribution.everloot")},
            "last_addon_import": self.repo.get_setting("last_addon_import"),
            "ahfyi_backfill": self.repo.get_setting("ahfyi_backfill"),
            "sample_data": bool(self.repo.get_setting("sample_data", False)),
        }

    # ── items ───────────────────────────────────────────────────────────────
    @_shared
    def search_items(self, market_id: str, q: str = "", limit: int = 100) -> list[dict]:
        today = epoch_day(self.clock())
        rows = self.repo.query(
            """SELECT p.item_key, p.market_value, p.units_listed, p.day, p.confidence, i.name, i.quality
               FROM price_daily p LEFT JOIN item i ON i.item_id = CAST(p.item_key AS INTEGER)
               WHERE p.market_id=? AND p.day=(SELECT MAX(day) FROM price_daily x WHERE x.market_id=p.market_id
                                               AND x.item_key=p.item_key)
                 AND (?='' OR i.name LIKE ? OR p.item_key=?)
               ORDER BY p.units_listed DESC LIMIT ?""",
            (market_id, q, f"%{q}%", q, int(limit)))
        out = []
        from .market.prefetch import scope as _prefetch
        with _prefetch(self.repo, market_id, [r["item_key"] for r in rows], self.clock()):     # GB-050
            for r in rows:
                a = analyse_item(self.repo, self.h, market_id, r["item_key"], self.clock(), r["name"])
                d20 = depth_costs(current_listings(self.repo, market_id, r["item_key"], a.observed_at), (20,)) \
                    if a.observed_at else {}
                out.append({"item_key": r["item_key"], "name": r["name"], "quality": r["quality"],
                            "buy20_avg": (d20.get("20") or {}).get("avg"),
                            "current": a.market_value, "live": a.live, "observed_at": a.observed_at,
                            "avg_30d": a.hist_avg_30d, "trend_7d": a.trends["7d"], "units": a.units,
                            "days_of_history": a.days_of_history,
                            "demand_per_day": a.demand.get("units_per_day"), "deviation": a.deviation_from_avg,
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
            row = {"market_id": m, "house_type": self.house_type(m), "here": m == market_id,
                   "market_value": a.market_value if a.live else None, "median_30d": a.hist_median_30d,
                   "current_min": a.current_min if a.live else None, "units": a.units if a.live else None,
                   "demand_per_day": a.demand.get("units_per_day"), "observed_at": a.observed_at, "cut_rate": cut}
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
        from .market import forecast as fc
        today = epoch_day(self.clock())
        rows = self.repo.price_daily(market_id, item_key, today - history_days + 1, today)
        ys, ws, _ = fc.series(rows, today - history_days + 1, today)
        f = fc.forecast(ys, ws, horizon, check_h)
        if f:
            f["from_day"] = today
        return f

    def swing(self, market_id: str, horizon: int = 3, limit: int = 150, min_prob: float = 0.6,
              min_roi: float = 0.10) -> dict:
        """Buy now, sell in `horizon` days: items whose forecast (and its backtest) say the price should
        recover enough to pay the AH cut. Estimates, never guarantees: every row carries its backtest."""
        import math
        from collections import Counter
        from .market import forecast as fc
        horizon = max(1, min(7, int(horizon)))
        now = self.clock()
        today = epoch_day(now)
        cut = cut_rate(self.house_type(market_id))
        keys = [r["item_key"] for r in self.repo.query(
            "SELECT item_key, AVG(units_listed) u, COUNT(*) n FROM price_daily WHERE market_id=? AND day>=? "
            "AND instr(item_key,'|')=0 GROUP BY item_key HAVING n>=? ORDER BY u DESC LIMIT ?",
            (market_id, today - 30, fc.MIN_OBS, limit))]
        names = self.names(keys)
        opps, skipped, skills = [], Counter(), []
        from .market.expiry import DepositRisk
        risk = DepositRisk(self.repo, now, FEES)       # the AH leg's expected deposit loss (GB-174, decision 6)
        for k in keys:
            f = self.price_forecast(market_id, k, horizon, horizon)
            if not f:
                skipped["needs 10+ days of history"] += 1
                continue
            bt = f["backtest"]
            if bt and bt["skill"] is not None:
                skills.append((bt["skill"], bt["points"], bt["coverage80"]))
            if not bt or bt["points"] < 5 or bt["skill"] is None or bt["skill"] >= 1:
                skipped["forecast no better than 'price stays the same' for this item"] += 1
                continue
            a = analyse_item(self.repo, self.h, market_id, k, now, names.get(k))
            if not a.live or a.observed_at is None:
                skipped["no current price"] += 1
                continue
            from .market.demand import sizing as _sz
            dpd = _sz(a.demand)                     # the low end of the estimate
            if not dpd or dpd < 1:
                skipped["sells too slowly to exit in time"] += 1
                continue
            d = f["days"][horizon - 1]
            mu, sd = d["mu"], d["sd"]
            exp_sell = math.exp(mu)          # the forecast's middle (median), not the skew-inflated mean
            buy_below = math.floor(exp_sell * (1 - cut) / (1 + min_roi))
            listings = sorted(current_listings(self.repo, market_id, k, a.observed_at), key=lambda l: l.unit)
            from .market.demand import share as _share
            cap = max(1, int(dpd * _share(a.demand) * horizon))   # what you can sell in the window at your share (25% until measured)
            units = cost = 0
            for l in listings:
                if l.unit > buy_below or units >= cap:
                    break
                take = min(l.quantity, cap - units)
                units += take
                cost += take * l.unit
            if not units:
                skipped["nothing listed cheap enough"] += 1
                continue
            avg = cost / units
            p = fc.prob_above(mu, sd, avg / (1 - cut))
            if p < min_prob:
                skipped[f"under {min_prob:.0%} chance of a profit"] += 1
                continue
            profit = round(exp_sell * (1 - cut) * units - cost)
            dep = _ah_deposit(risk, market_id, k, units, a.demand)
            profit -= dep["deposit_cost"] or 0
            opps.append({**dep, "item_key": k, "name": names.get(k), "buy_below": buy_below, "units": units, "cost": cost,
                         "avg_cost": round(avg), "expected_sell": round(exp_sell), "sell_lo": d["lo"], "sell_hi": d["hi"],
                         "expected_profit": profit, "roi": round(profit / cost, 4) if cost else None,
                         "prob_profit": round(p, 3), "horizon_days": horizon, "model": f["model"],
                         "half_life_days": f["half_life_days"], "fair_value": f["fair_value"],
                         "market_value": a.market_value, "demand_per_day": dpd, "backtest": bt,
                         "data_as_of": a.observed_at})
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
        return {"horizon_days": horizon, "cut_rate": cut, "evaluated": len(keys), "opportunities": opps,
                "deposit_note": DEPOSIT_NOTE,
                "skipped": [{"reason": r, "count": n} for r, n in skipped.most_common()], "backtest": summary,
                "rules": {"min_prob": min_prob, "min_roi": min_roi, "capture": 0.25}}

    # ── disenchanting ───────────────────────────────────────────────────────
    def characters_at(self, market_id: str | None) -> set[int]:
        """The characters that can buy and sell at this market: same region, the market's realm (per-realm
        markets) and, at a faction house, that faction (a Neutral house: either). A character whose
        faction or realm isn't known yet counts (as before). GB-176."""
        mk = self.repo.get_market(market_id) if market_id else None
        rows = self.repo.query("SELECT character_id, region, faction, realm FROM character")
        if mk is None:
            return {int(r["character_id"]) for r in rows}
        from .markets import realm_slug
        out = set()
        for r in rows:
            if r["region"] and mk.region and r["region"] != mk.region:
                continue
            if mk.realm and r["realm"] and realm_slug(str(r["realm"]).split("#")[0]) != mk.realm:
                continue
            if mk.faction in ("alliance", "horde") and r["faction"] in ("alliance", "horde") and r["faction"] != mk.faction:
                continue
            out.add(int(r["character_id"]))
        return out

    def _char_labels(self) -> dict[int, str]:
        """How each character is named in plans: its name, plus its realm where two share a name (GB-096)."""
        rows = self.repo.query("SELECT character_id, name, realm FROM character")
        count: dict[str, int] = {}
        for r in rows:
            count[r["name"]] = count.get(r["name"], 0) + 1
        return {int(r["character_id"]): (f"{r['name']} ({str(r['realm']).split('#')[0]})"
                                         if count[r["name"]] > 1 and r["realm"] else r["name"]) for r in rows}

    def has_enchanter(self, market_id: str | None = None) -> bool:
        """Someone with Enchanting; with a market, only a character who can trade there (GB-176)."""
        here = self.characters_at(market_id) if market_id else None
        return any(here is None or int(r["character_id"]) in here for r in self.repo.query(
            "SELECT cp.character_id FROM character_profession cp JOIN profession p USING (profession_id) "
            "WHERE p.name='Enchanting'"))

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

    def disenchant_value(self, market_id: str, item_id: int, table=None, _cache: dict | None = None) -> dict | None:
        from .market.disenchant import table_for
        table = table if table is not None else table_for(self.repo)
        info = self.repo.items([item_id]).get(item_id) or {}
        cache = _cache if _cache is not None else {}
        d = table.value(info, lambda m: self.unit_price(market_id, m, cache))
        if d:
            cut = cut_rate(self.house_type(market_id))
            d["net"] = round(d["value"] * (1 - cut))
            names = self.names([str(m["item_id"]) for m in d["materials"]])
            for m in d["materials"]:
                m["name"] = names.get(str(m["item_id"]))
        return d

    def my_auctions(self) -> dict:
        """Every character's auctions at every house, as the addon last saw them: undercut or not, what
        they'd pay after the cut, against what you paid (Flip/Craft Tracker) and the market."""
        now = self.clock()
        rows = self.repo.query("""SELECT a.*, c.name character, c.guid character_guid FROM own_auction a
                                  JOIN character c USING (character_id)
                                  ORDER BY a.seen_at DESC""")
        names = self.names([str(r["item_id"]) for r in rows])
        try:
            from .flipping.tracker import track
            paid = {p["item_id"]: p["avg_cost"] for p in track(self, 90)["open"]}
        except Exception:  # noqa: BLE001 - no mail data
            paid = {}
        out, cache, tms = [], {}, {}
        from .market.expiry import DepositRisk
        from .market.owned import commodity_status, resolve
        risk = DepositRisk(self.repo, now, FEES)
        # a row the addon sent without a unit holds the game's raw buyoutAmount: per unit for a commodity,
        # the whole auction otherwise; read with what the app knows about the item (market/owned.py)
        commodity = commodity_status(self.repo, {r["item_id"] for r in rows
                                                 if not r.get("unit_price") and (r["quantity"] or 1) > 1}, now)
        from .alerts import MAX_AUCTION_MS
        # GB-170: one rule with alerts.py: an auction ends at seen_at + its time left (capped at the longest
        # duration, 48 h; unknown time left: 48 h). A row past that hasn't sold (no sale mail yet) and is
        # no longer listed: "ended", out of every total, never "active".
        prices: dict[int, dict] = {}
        own: dict[tuple, list] = {}
        for r in rows:
            qty = max(1, r["quantity"])
            prices[id(r)] = resolve(r["buyout"], qty, r.get("unit_price"), commodity.get(r["item_id"]))
            left = r["time_left_s"] * 1000 if r["time_left_s"] else MAX_AUCTION_MS     # 0/None: not recorded
            ends = (r["seen_at"] or 0) + min(max(0, left), MAX_AUCTION_MS)
            r_state = "sold" if r["status"] == 1 else ("ended" if now > ends else "active")   # alerts.py: ends < now
            prices[id(r)].update(ends=ends, state=r_state)
            if r_state == "active" and r["market_id"]:
                own.setdefault((r["market_id"], r["item_id"]), []).append(
                    (r["auction_id"], prices[id(r)]["unit"], qty))
        comp_cache: dict = {}
        for r in rows:
            m, iid, qty = r["market_id"], r["item_id"], max(1, r["quantity"])
            price = prices[id(r)]
            unit, total = price["unit"], price["total"]
            a = None
            if m:
                key = (m, iid)
                if key not in cache:
                    cache[key] = analyse_item(self.repo, self.h, m, str(iid), now)
                a = cache[key]
            cut = cut_rate(self.house_type(m) if m else None)
            # other sellers' listings only (GB-066): your own cheaper auction of the item is not an undercut
            comp = None
            if a and a.live and a.observed_at is not None:
                ck = (m, iid)
                if ck not in comp_cache:
                    comp_cache[ck] = _competitor_listings(self.repo, m, str(iid), a.observed_at, own.get(ck, []))
                comp = comp_cache[ck]
            cheapest = min((u for u, _ in comp), default=None) if comp is not None else None
            ahead = None
            if comp is not None and unit:
                ahead = sum(q for u, q in comp if u < unit)
            state = price["state"]
            sold = state == "sold"
            undercut = state == "active" and cheapest is not None and unit is not None and cheapest < unit
            net = round(total * (1 - cut)) if total else None
            cost = paid.get(iid)
            from .market.demand import sizing
            from .market.demand import share as _dshare
            dpd = sizing(a.demand) if a else None
            out.append({"character": r["character"], "character_id": r["character_id"],
                        "character_guid": r.get("character_guid"), "auction_id": r["auction_id"],
                        "house": "neutral" if r["house"] == "n" else "faction",
                        "market_id": m, "item_id": iid, "name": names.get(str(iid)), "quantity": qty,
                        "buyout": total, "unit": round(unit) if unit else None, "unit_basis": price["basis"],
                        "status": state,
                        # the time left NOW (GB-170): seen_at + time left at the last save, minus what has passed
                        "time_left_h": (round(max(0, price["ends"] - now) / 3_600_000, 1)
                                        if state == "active" and r["time_left_s"] else None),
                        "time_left_seen_h": round(r["time_left_s"] / 3600, 1) if r["time_left_s"] else None,
                        "ends_at": price["ends"] if not sold else None,
                        "seen_at": r["seen_at"], "cheapest": cheapest, "undercut": undercut,
                        "undercut_by": round(unit - cheapest) if undercut else None, "units_ahead": ahead,
                        "market_value": a.market_value if a and a.live else (a.hist_median_30d if a else None),
                        "net": net, "cost_each": cost,
                        "expected_profit": round(net - cost * qty) if (net is not None and cost) else None,
                        "days_to_sell": round(((ahead or 0) + qty) / (dpd * _dshare(a.demand)), 1) if dpd else None})
            if state == "active" and m and a is not None:
                # trust of "cheapest now" / the expected sale (P3-03): the item's sell quote at that house
                tm = tms.setdefault(m, TrustModel(self.repo, self.h, m, now))
                tm._a.setdefault(str(iid), a)
                out[-1].update(tm.sell_price(str(iid)).fields())
            elif sold:
                # sold: the mail says what came in (actual); dated by when the addon saw it
                out[-1].update(conf=0.95, age=max(0, (now - r["seen_at"]) // 1000) if r["seen_at"] else None,
                               basis="sales", flags=[])
            if state == "active" and m:
                # expected deposit cost: this listing's deposit is lost if it expires, and each relist pays again
                from .market.expiry import apply as apply_deposit_risk
                apply_deposit_risk(out[-1], risk.assess(m, iid, qty, a.demand if a else None, ahead or 0),
                                   profit_key="expected_profit", roi_key=None, explanation_key=None, assumptions_key=None)
        active = [o for o in out if o["status"] == "active"]
        return {"auctions": out, "active": len(active), "ended": sum(1 for o in out if o["status"] == "ended"),
                "undercut": sum(1 for o in active if o["undercut"]),
                "listed_value": sum(o["net"] or 0 for o in active),
                "sold_waiting": sum(o["net"] or 0 for o in out if o["status"] == "sold"),
                "expected_profit": sum(o["expected_profit"] or 0 for o in active),
                "deposit_cost": sum(o["deposit_risk"]["cost"] for o in active if (o.get("deposit_risk") or {}).get("known")),
                "oldest_seen": min((o["seen_at"] for o in out), default=None),
                "note": "From the addon (0.10.7+): open each auction house once (the Auctions tab lists them) so it can "
                        "record your auctions there; they update on your next save."}

    def disenchant_finder(self, market_id: str, min_roi: float = 0.10, limit: int = 200) -> dict:
        """Weapons and armour on the AH worth buying to disenchant: the cheapest listings vs the average
        value of what disenchanting gives (materials sold at their market value, after the cut)."""
        from .market.disenchant import DE_CLASSES, DE_QUALITIES, skill_needed, table_for
        from .market.history import NEWEST_SCAN_MAX_MS
        now = self.clock()
        table = table_for(self.repo)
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
            d = table.value(info, lambda m: self.unit_price(market_id, m, cache))
            if not d or d["priced_share"] < 0.8:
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
                        "materials": d["materials"], "band": d["band"]})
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
        from .market.disenchant import ClassicDisenchantTable
        return {"rows": out[:limit], "scan_at": newest["t"], "cut_rate": cut, "min_roi": min_roi,
                "table": "Classic disenchant table (built in; Forever may differ)" if isinstance(table, ClassicDisenchantTable)
                         else "Everloot's player-reported disenchant results (Classic table where they have none)",
                "has_enchanter": self.has_enchanter(market_id),
                "deposit_note": "deposits not included: the materials' AH deposits (lost when a listing expires) "
                                "are not taken off the profit",
                "notes": ["value = the average outcome of one disenchant; a single one can give less (or a shard)",
                          "deposits not included: the materials' AH deposits (lost when a listing expires) are not "
                          "taken off the profit (GB-174)",
                          "materials valued at their market value now (else 30-day median) after the AH cut, as if you sell them",
                          "buy at or below 'Buy ≤' for at least your minimum return"]}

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
        return {"forecast": fcast, "houses": houses, "analysis": a.to_dict(), "meta": meta, "variant": variant, "history": hist, "disenchant": de,
                "buy_quote": bq.to_dict(), "sell_quote": sq.to_dict(),
                "your_sales": your_sales[0] if your_sales else None,
                "listings": listings, "snapshots": obs, "held_units": held, "signal": sig.__dict__, "depth": depth,
                "weekdays": self.weekday_profile(market_id, item_key)}

    # ── flips / signals / capital ───────────────────────────────────────────
    @_shared
    def flips(self, market_id: str, strategy: str = "balanced", limit_items: int = 400,
              short_history: bool | None = None) -> dict:
        """short_history None = the saved choice (Flipping page toggle; the addon's Deals tab follows it)."""
        import re
        from collections import Counter
        if not isinstance(strategy, str) or strategy not in STRATEGIES:     # was a KeyError (SVC-010 / GB-114)
            raise ValueError(f"unknown strategy {strategy!r}; one of {', '.join(STRATEGIES)}")
        st = STRATEGIES[strategy]
        if short_history is None:
            short_history = bool(self.repo.get_setting("flip.short_history", False))
        ht = self.house_type(market_id)
        today = epoch_day(self.clock())
        keys = [r["item_key"] for r in self.repo.query(
            """SELECT item_key, MAX(u) u FROM (
                 SELECT item_key, units_listed u FROM price_daily WHERE market_id=? AND day>=?
                 UNION ALL
                 SELECT item_key, quantity u FROM external_daily WHERE market_id=? AND day>=?)
               GROUP BY item_key ORDER BY u DESC LIMIT ?""",
            (market_id, today - 30, market_id, today - 30, limit_items))]
        names = self.names(keys)
        opps, signals, reasons = [], [], Counter()
        try:
            from .market.impact import calibrate
            impact = calibrate(self.repo, market_id, self.clock())
        except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the page
            impact = None
        from .market.expiry import DepositRisk
        risk = DepositRisk(self.repo, self.clock(), FEES)
        risk_in: dict = {}                               # item_key -> (demand, units listed cheaper than the resale)
        model = TrustModel(self.repo, self.h, market_id, self.clock())
        from .market.prefetch import scope as _prefetch
        with _prefetch(self.repo, market_id, keys, self.clock()):         # per-house bulk reads (GB-048)
            for k in keys:
                a = analyse_item(self.repo, self.h, market_id, k, self.clock(), names.get(k))
                model._a[k] = a
                o, why = evaluate_flip(self.repo, a, st, house_type=ht, fee_model=FEES, short_history=short_history,
                                       impact=impact)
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
                    from .market.expiry import cheaper_units
                    risk_in[k] = (a.demand, cheaper_units(current_listings(self.repo, market_id, k, a.observed_at),
                                                          o.expected_resale_unit, o.units_available))
                else:
                    for w in why[:1]:
                        reasons[re.sub(r"\s*\((have|cheapest)[^)]*\)", "", w)] += 1
                s = signal_for(a, flip=o)
                if s.signal != "WATCH" or a.live:
                    sq = model.sell_price(k)
                    signals.append({"item_key": k, "name": names.get(k), **s.__dict__, "market_value": a.market_value,
                                    "median_30d": a.hist_median_30d, "observed_at": a.observed_at,
                                    **sq.fields(), "conf": s.confidence})
        opps.sort(key=lambda o: -o["expected_net_profit"])
        from .market.deposits import apply_to_opportunities
        from .money import format_copper
        apply_to_opportunities(self.repo, opps, market_key=None, market_id=market_id, units_key="units_available",
                               fmt=format_copper)
        from .market.expiry import apply as apply_deposit_risk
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
            kept.append(o)
        opps = kept
        opps.sort(key=lambda o: -o["expected_net_profit"])
        from .flipping import scorecard as _sc          # rules the Scorecard demoted: marked, ranked last
        demoted = _sc.apply(self, market_id, opps, signals)
        return {"strategy": st.__dict__, "opportunities": opps, "signals": signals, "evaluated": len(keys),
                "demoted_rules": demoted,
                "short_history": short_history, "provisional": sum(1 for o in opps if o.get("provisional")),
                "rejected": sum(reasons.values()),
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate, "house_type": ht, "rate": cut_rate(ht)}, "impact_model": impact}

    # ── profession shuffles ─────────────────────────────────────────────────
    def shuffles(self, market_id: str, *, character_id: int | None = None, depth: int = 3,
                 min_roi: float = 0.05, disenchant: bool = True) -> dict:
        from .crafting.shuffle import DE_CLASSES, DE_QUALITIES, Price, ShuffleEngine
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
                from .market.demand import share as _share
                cache[item] = Price(v, basis, q.observed_at, a.demand.get("units_per_day"), a.units,
                                    _share(a.demand), q.confidence, q.flags, q.age_s) if v else None
            return cache[item]

        def ah_buy(item: int) -> Price | None:
            """The BUY leg: live listings as they are (a lone high listing is the price, GI-003); not
            current -> max(median, last seen), flagged stale/diverging (GI-002)."""
            if item not in buy_cache:
                a = model.analysis(item)
                seen.setdefault(item, a)
                q = model.buy_price(item)
                quotes[("buy", item)] = q
                from .market.demand import share as _share
                buy_cache[item] = Price(q.value, _words(q, a), q.observed_at, a.demand.get("units_per_day"), a.units,
                                        _share(a.demand), q.confidence, q.flags, q.age_s) if q.value else None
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
        return {"shuffles": found[:200], "names": {str(k): v for k, v in names.items()}, "cut_rate": cut,
                "recipes_known": len(recipes), "enchanters": enchanters, "starts_considered": len(starts),
                "disenchant_bands": len(bands), "depth": depth,
                "notes": ["what you buy is priced at what is listed now (not current: the higher of the median and "
                          "the last price seen, flagged); what you sell at the market value, guarded against a few "
                          "high listings (not current: the lower of the median and the last price seen)",
                          "prices are AH market values (or medians) and recorded vendor prices; they move",
                          "crafted outputs use the recipe's expected yield",
                          "disenchant results are Everloot's player-reported averages per item band",
                          "skill requirements for disenchanting aren't checked"]}

    def _shuffle_deposits(self, market_id: str, now: int, found: list[dict], prices: dict, seen: dict) -> None:
        """Expected deposit cost (market/expiry.py) of what one run of each shuffle lists on the AH,
        taken off its profit per run and per unit."""
        import math
        from .market.expiry import DepositRisk, cheaper_units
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

    # ── gold guides ─────────────────────────────────────────────────────────
    def guides(self, market_id: str | None, *, category: str | None = None, state: str | None = None,
               level: int | None = None, q: str = "", include_hidden: bool = False) -> dict:
        from .guides.service import load_library
        if not self.repo.one("SELECT 1 FROM guide WHERE origin='curated' LIMIT 1"):
            load_library(self.repo)
        cond, params = ["1=1"], []
        if category:
            cond.append("g.category=?"); params.append(category)
        if state:
            cond.append("g.user_state=?"); params.append(state)
        elif not include_hidden:
            cond.append("g.user_state!='hidden'")
        if level is not None:
            cond.append("(g.level_min IS NULL OR g.level_min<=?) AND (g.level_max IS NULL OR g.level_max>=?)")
            params += [level, level]
        if q:
            cond.append("(g.title LIKE ? OR g.summary LIKE ? OR s.name LIKE ?)"); params += [f"%{q}%"] * 3
        rows = self.repo.query(
            f"""SELECT g.*, s.name creator, s.platform FROM guide g LEFT JOIN guide_source s USING (source_key)
                WHERE {' AND '.join(cond)} ORDER BY g.published_at IS NULL, g.published_at DESC, g.added_at DESC LIMIT 300""", params)
        for r in rows:
            r["details"] = json.loads(r.pop("details_json") or "{}")
        sources = self.repo.query("SELECT * FROM guide_source ORDER BY follow DESC, name")
        cats = [r["category"] for r in self.repo.query("SELECT DISTINCT category FROM guide WHERE category IS NOT NULL")]
        return {"guides": rows, "sources": sources, "categories": sorted(cats),
                "feed": self.repo.get_setting("guides.feed"), "about": self.repo.get_setting("guides.library_about"),
                "market": market_id}

    def guide_check(self, market_id: str | None, guide_id: str) -> dict:
        """Check a guide against YOUR data: its items' prices now, its zones on the routes map, your own
        sessions there, and for vendor-flip guides the vendor items that currently beat the AH."""
        g = self.repo.one("SELECT * FROM guide WHERE guide_id=?", (guide_id,))
        if not g:
            raise ValueError("unknown guide")
        d = json.loads(g["details_json"] or "{}")
        ht = self.house_type(market_id) if market_id else "faction"
        cut = cut_rate(ht)
        items = []
        for name in d.get("items") or []:
            r = self.repo.one("SELECT item_id, name, quality, vendor_sell FROM item WHERE lower(name)=lower(?)", (name,))
            if not r:
                items.append({"name": name, "found": False}); continue
            a = analyse_item(self.repo, self.h, market_id, str(r["item_id"]), self.clock(), r["name"]) if market_id else None
            items.append({"name": r["name"], "found": True, "item_id": r["item_id"], "quality": r["quality"],
                          "vendor_sell": r["vendor_sell"],
                          "market_value": a.market_value if a else None, "live": a.live if a else False,
                          "median_30d": a.hist_median_30d if a else None, "trend_7d": a.trends.get("7d") if a else None,
                          "observed_at": a.observed_at if a else None,
                          "demand_per_day": a.demand.get("units_per_day") if a else None,
                          "net_after_cut": int((a.market_value or a.hist_median_30d) * (1 - cut))
                          if a and (a.market_value or a.hist_median_30d) else None})
        zones = []
        for z in d.get("zones") or []:
            m = self.repo.one("SELECT map_id, name FROM map_name WHERE lower(name)=lower(?)", (z,))
            sess = self.repo.query("SELECT session_id FROM farming_session WHERE lower(zone)=lower(?) AND ended_at IS NOT NULL",
                                   (z,))
            zones.append({"name": z, "map_id": m["map_id"] if m else None, "your_sessions": len(sess)})
        observed = None
        zone_names = {z.lower() for z in d.get("zones") or []}
        if zone_names and market_id:
            mine = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "").lower() in zone_names]
            if mine:
                gph = sorted(x["gph_net_estimated"] for x in mine)
                observed = {"sessions": len(mine), "median_gph": round(gph[len(gph) // 2])}
        out = {"guide_id": guide_id, "items": items, "zones": zones, "your_result": observed,
               "claimed_gph": g["claimed_gph"], "claim_note": g["claim_note"], "user_gph": g["user_gph"],
               "cut_rate": cut, "market": market_id}
        if d.get("check") == "vendor_flips" and market_id:
            out["vendor_flips"] = self.vendor_flips(market_id)
        return out

    def cleared(self, market_id: str, item_key: str, days: int = 7) -> dict | None:
        """What actually left the AH, between Blizzard snapshots up to 12 h apart, counted by the same
        removal classifier as demand (market/lifecycle.classify_pair, with the weights measured on your
        own auctions; ENG-018): units bought out of stacks (certain), early removals weighted by how
        likely they were sales (cancels excluded), ambiguous ones by the chance they went before
        expiring, and listings posted and bought between two snapshots.
        {units (expected sales), certain_units, per_day, sold_unit (the price they sold around:
        sold value / expected units, as demand's cleared_price), pairs, span_days} or None without
        Blizzard snapshot pairs."""
        from .market.demand import _weights
        from .market.lifecycle import FIELDS, MAX_GAP_MS, classify_pair
        now = self.clock()
        since = now - days * DAY_MS
        rows = self.repo.query(
            """SELECT o.observed_at, o.auction_ref, o.quantity, o.unit_buyout, o.time_left, b.scope
               FROM auction_observation o JOIN ingest_batch b USING (batch_id)
               WHERE o.market_id=? AND o.item_key=? AND o.source='blizzard_api' AND o.observed_at>=?
               ORDER BY o.observed_at""",
            (market_id, item_key, since))
        if not rows:
            return None
        scope = rows[-1]["scope"]
        snaps: dict[int, dict] = {}
        for r in rows:
            snaps.setdefault(r["observed_at"], {})[r["auction_ref"]] = (item_key, r["quantity"], r["unit_buyout"],
                                                                         r["time_left"])
        times = [t["observed_at"] for t in self.repo.query(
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
        r = self.repo.one("SELECT auction_ref FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at=? "
                          "AND unit_buyout IS NOT NULL ORDER BY unit_buyout LIMIT 1", (market_id, item_key, at))
        if not r or not r["auction_ref"]:
            return None
        first = self.repo.one("SELECT MIN(observed_at) t FROM auction_observation WHERE market_id=? AND item_key=? "
                              "AND auction_ref=?", (market_id, item_key, r["auction_ref"]))
        return round((at - first["t"]) / 3_600_000, 1) if first and first["t"] else None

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
        from .market.expiry import DepositRisk
        risk = DepositRisk(self.repo, self.clock(), FEES)   # expected deposit loss per unit (GB-174, decision 6)
        for iid, (price, source, _) in vend.items():
            if iid not in have:
                continue
            a = analyse_item(self.repo, self.h, market_id, str(iid), self.clock(), (names.get(iid) or {}).get("name"))
            asks = [v for v in (a.market_value if a.live else None, a.hist_median_30d) if v]
            if not asks:
                continue
            ask = min(asks)
            if int(ask * (1 - cut)) <= price:
                continue                                   # not even the asking price pays
            cl = self.cleared(market_id, str(iid))
            if cl is not None:
                if not cl["units"]:
                    skipped["listed above vendor price, but none sold in 7 days"] += 1
                    continue
                sell, per_day, basis = min(ask, cl["sold_unit"]), cl["per_day"], "sold price (7 days, as the demand model counts sales)"
            else:
                per_day = a.demand.get("units_per_day")
                if not per_day:
                    skipped["no sign it sells (needs Blizzard snapshots or two full scans)"] += 1
                    continue
                sell, basis = ask, "market value (no sale prices yet)"
            if per_day < 0.5:
                skipped["sells under one every two days"] += 1
                continue
            supply_days = round((a.units or 0) / per_day, 1) if per_day else None
            if supply_days is not None and supply_days > 14:
                skipped["already 14+ days of stock listed at the current sales pace"] += 1
                continue
            stuck_h = self.cheapest_listing_age_h(market_id, str(iid), a.observed_at) if a.observed_at else None
            net = int(sell * (1 - cut))
            if net <= price:
                skipped["sells, but not for more than the vendor price after the cut"] += 1
                continue
            from .market.demand import share as _share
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
        to_vendor = []
        from .market.history import NEWEST_SCAN_MAX_MS
        now = self.clock()
        scan_age_h = round((now - last["observed_at"]) / 3_600_000, 1) if last else None
        stale = bool(last) and now - last["observed_at"] > NEWEST_SCAN_MAX_MS     # GI-045: listings that old are gone
        if last and not stale:
            rows = self.repo.query(
                """SELECT o.item_id, i.name, i.quality, i.vendor_sell, o.unit_buyout, SUM(o.quantity) qty, COUNT(*) n
                   FROM auction_observation o JOIN item i ON i.item_id=o.item_id
                   WHERE o.batch_id=? AND o.unit_buyout IS NOT NULL AND i.vendor_sell > o.unit_buyout
                   GROUP BY o.item_id, o.unit_buyout ORDER BY o.item_id, o.unit_buyout""", (last["batch_id"],))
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
            to_vendor = sorted(agg.values(), key=lambda a: -a["profit"])[:limit]
            _trust_rows(TrustModel(self.repo, self.h, market_id, self.clock()), to_vendor, buy="item_id")
        return {"vendor_to_ah": to_ah, "vendor_to_ah_skipped": skipped, "ah_to_vendor": to_vendor,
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

    def shopping_list(self, market_id: str, wants: list[tuple[int, int]], *, character_id: int | None = None,
                      craft_intermediates: bool = True) -> dict:
        """Materials for several crafts at once: totals, the cheapest source of each (AH, vendor or
        crafting it yourself from a known recipe), and the real AH cost of buying that many from the
        current listings."""
        import math
        from collections import Counter
        from .crafting.shuffle import Price, ShuffleEngine
        now = self.clock()
        cut = cut_rate(self.house_type(market_id))
        all_recipes = {r.recipe_id: r for r in self.repo.recipes()}
        chars = {c["character_id"]: c["name"] for c in self.repo.characters()}
        here = self.characters_at(market_id)          # a recipe known only on another realm/faction can't be used here (GB-176)
        owner: dict[int, str] = {}
        for cid in ([character_id] if character_id else [c for c in chars if int(c) in here]):
            for rid in self.repo.known_recipe_ids(cid):
                owner.setdefault(rid, chars.get(cid, str(cid)))
        cache: dict[int, Price | None] = {}
        bcache: dict[int, Price | None] = {}
        model = TrustModel(self.repo, self.h, market_id, now)     # buy and sell legs differ (GI-003)

        def _words(q) -> str:
            return {"live": "AH now", "median": f"AH {q.days}-day median", "last_seen": "AH last seen"}.get(q.basis, q.basis)

        def ah(item: int) -> Price | None:
            """What a product SELLS for (outlier-guarded)."""
            if item not in cache:
                a, q = model.analysis(item), model.sell_price(item)
                cache[item] = Price(q.value, _words(q), q.observed_at, a.demand.get("units_per_day"), a.units,
                                    None, q.confidence, q.flags, q.age_s) if q.value else None
            return cache[item]

        def ah_buy(item: int) -> Price | None:
            """What a material costs to BUY: the listings as they are; not current -> max(median, last seen)."""
            if item not in bcache:
                a, q = model.analysis(item), model.buy_price(item)
                bcache[item] = Price(q.value, _words(q), q.observed_at, a.demand.get("units_per_day"), a.units,
                                     None, q.confidence, q.flags, q.age_s) if q.value else None
            return bcache[item]
        vbuy = {i: v[0] for i, v in self.repo.vendor_buy_prices().items()}
        eng = ShuffleEngine(recipes=[r for rid, r in all_recipes.items() if rid in owner], ah_price=ah,
                            vendor_buy=vbuy, vendor_sell={}, disenchant=lambda i: None, cut=cut,
                            can_disenchant=False, recipe_owner=owner, ah_buy=ah_buy)
        need: Counter = Counter()
        crafts, produce, missing = [], [], []
        for rid, n in wants:
            r = all_recipes.get(rid)
            if not r or n <= 0:
                missing.append(rid)
                continue
            crafts.append({"recipe_id": rid, "recipe": r.name, "profession": r.profession, "crafts": n,
                           "known_by": owner.get(rid), "kind": "requested"})
            for g in r.reagents:
                need[g.item_id] += g.quantity * n
            for o in r.outputs:
                q, _ = o.expected()
                produce.append({"item": o.item_id, "qty": round(q * n, 2), "price": (ah(o.item_id) or Price(0, "")).value})
        # replace materials that are cheaper to craft yourself (one level at a time, at most 3)
        buy: Counter = Counter()
        for _ in range(3):
            nxt: Counter = Counter()
            for item, qty in need.items():
                plan = eng.acquire(item, 1) if craft_intermediates else None
                if plan is not None and plan.kind == "craft":
                    r = all_recipes[plan.detail["recipe_id"]]
                    q, _ = r.outputs[0].expected()
                    times = math.ceil(qty / q) if q else 0
                    crafts.append({"recipe_id": r.recipe_id, "recipe": r.name, "profession": r.profession,
                                   "crafts": times, "known_by": owner.get(r.recipe_id), "kind": "intermediate",
                                   "makes": item, "qty": qty, "cost_each": round(plan.value, 1),
                                   "buy_each": (ah_buy(item) or Price(None, "")).value})
                    for g in r.reagents:
                        nxt[g.item_id] += g.quantity * times
                else:
                    buy[item] += qty
            need = nxt
            if not need:
                break
        buy.update(need)
        lines, total, short = [], 0, []
        for item, qty in sorted(buy.items()):
            p, v = ah_buy(item), vbuy.get(item)
            q = model.buy_price(item)
            line = {"item": item, "qty": qty, "vendor_price": v, "ah_price": p.value if p else None,
                    "ah_basis": p.basis if p else None, "units_listed": p.units_listed if p else None}
            # the real cost of buying that many: walk the LIVE listings only (GI-043); a 14-hour-old ladder,
            # or a median, isn't what you can buy now
            w = model.walk(item, qty)
            line["listed_now"] = w["available"]
            ah_total = w["total"]
            if v is not None and (ah_total is None or v * qty <= ah_total):
                line.update(source="vendor", total=v * qty, max_unit=v, basis="vendor", conf=0.95, age=None, flags=[],
                            quote=None)
            elif ah_total is not None:
                line.update(source="AH", total=ah_total, max_unit=w["max_unit"], depth_ok=True, from_listings=True,
                            **q.fields())
            elif p is not None and w["listed_now"]:
                # only some of it is listed: no total, and the line can't count towards a profit (GI-003)
                line.update(source="AH", total=None, max_unit=w["max_unit"], depth_ok=False, from_listings=False,
                            available=w["available"], note=f"only {w['available']} available now", **q.fields())
                line["flags"] = line["flags"] + ["short_depth"]
                short.append(item)
            elif p is not None:
                # not listed now: an estimate at the buy price (max(median, last seen)), flagged, never "listed"
                line.update(source="AH", total=p.value * qty, max_unit=p.value, depth_ok=False, from_listings=False,
                            estimate=True, note=f"not listed now: {q.label}", **q.fields())
                if "not_listed" not in line["flags"]:
                    line["flags"] = line["flags"] + ["not_listed"]
                short.append(item)
            else:
                line.update(source="unknown", total=None, max_unit=None, basis="none", conf=0.0, age=None,
                            flags=["no_price"], quote=None)
                short.append(item)
            total += line["total"] or 0
            lines.append(line)
        value = sum(x["qty"] * (x["price"] or 0) for x in produce)
        # selling the products on the AH: the expected deposit loss (GB-174, decision 6)
        from .market.expiry import DepositRisk
        risk = DepositRisk(self.repo, now, FEES)
        dep_total, dep_unknown = 0, 0
        for x in produce:
            if not x["price"] or x["qty"] <= 0:
                continue
            d = _ah_deposit(risk, market_id, str(x["item"]), x["qty"], model.analysis(x["item"]).demand)
            x.update(d)
            if d["deposit_cost"] is None:
                dep_unknown += 1
            else:
                dep_total += d["deposit_cost"]
        ids = {x["item"] for x in lines} | {x["item"] for x in produce} | {c.get("makes") for c in crafts if c.get("makes")}
        names = {str(i): (self.repo.items([i]).get(i) or {}).get("name") for i in ids if i}
        # an expected profit only when every material can be bought now at the listed total
        complete = not short
        t = combine_quotes([model.sell_price(x["item"]) for x in produce]
                           + [model.buy_price(x["item"]) for x in lines if x["source"] == "AH"])
        t.pop("observed_at", None)
        return {"buy": lines, "crafts": crafts, "produce": produce, "total_cost": total,
                "produce_value": round(value), "produce_net": round(value * (1 - cut)), "cut_rate": cut,
                "complete": complete, "not_buyable_now": short,
                "expected_profit": round(value * (1 - cut)) - total - dep_total if complete else None,
                "deposit_cost": dep_total,
                "deposit_note": (f"deposits not included for {dep_unknown} product(s): not known here" if dep_unknown
                                 else "expected deposit loss included (deposit x expected expiries)"),
                "profit_note": None if complete else
                "no expected profit: some materials aren't listed now, or not in that quantity (see each line)",
                "missing_recipes": missing, "names": names, **t,
                "notes": ["AH totals walk the listings of the current scan (the real cost of buying that many); "
                          "a material not listed now is an estimate at the higher of its median and its last price "
                          "seen, and one listed in a smaller quantity says how many are available",
                          "a material is crafted instead of bought only with a recipe one of your characters knows",
                          "vendor prices count only for unlimited stock"]}

    def set_guide_state(self, guide_id: str, *, state: str | None = None, notes: str | None = None,
                        user_gph: int | None = None, status: str | None = None) -> dict:
        if not self.repo.one("SELECT 1 FROM guide WHERE guide_id=?", (guide_id,)):
            raise ValueError("unknown guide")
        if state is not None:
            if state not in ("new", "saved", "tried", "hidden"):
                raise ValueError("state must be new|saved|tried|hidden")
            self.repo.conn.execute("UPDATE guide SET user_state=? WHERE guide_id=?", (state, guide_id))
        if notes is not None:
            self.repo.conn.execute("UPDATE guide SET user_notes=? WHERE guide_id=?", (notes[:4000], guide_id))
        if user_gph is not None:
            self.repo.conn.execute("UPDATE guide SET user_gph=? WHERE guide_id=?", (max(0, int(user_gph)), guide_id))
        if status is not None:
            if status not in ("active", "caution", "exploit_banned", "nerfed", "unreviewed"):
                raise ValueError("bad status")
            self.repo.conn.execute("UPDATE guide SET status=? WHERE guide_id=?", (status, guide_id))
        self.repo.commit()
        return self.repo.one("SELECT guide_id, user_state, user_notes, user_gph, status FROM guide WHERE guide_id=?",
                             (guide_id,))

    def add_guide_link(self, url: str, title: str | None, category: str | None) -> dict:
        from .guides.service import guess_category, video_id
        url = url.strip()
        if not re.match(r"^https://", url):
            raise ValueError("link must start with https://")
        vid = video_id(url)
        # GB-180 / SVC-005: the id was a slug cut to [8:90] (2 host characters lost, the rest past 90 ignored,
        # '_' == '-'), so page 2 of a forum thread collided with page 1 and INSERT OR IGNORE dropped it while
        # the call returned page 1 as if saved. Now: a readable slug plus a hash of the whole URL.
        import hashlib
        slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"^https://(www\.)?", "", url.lower())).strip("-")[:60]
        gid = f"yt:{vid}" if vid else f"web:{slug}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"
        old = self.repo.one("SELECT * FROM guide WHERE guide_id=? OR (url=? AND origin='user')", (gid, url))
        if old is not None:
            # already in the library (yours, or a curated guide with this video): say so, and save it if it isn't
            if old["user_state"] in (None, "new"):
                self.repo.conn.execute("UPDATE guide SET user_state='saved' WHERE guide_id=?", (old["guide_id"],))
                self.repo.commit()
            return {**(self.repo.one("SELECT * FROM guide WHERE guide_id=?", (old["guide_id"],)) or {}), "already": True}
        title = (title or "").strip() or url
        self.repo.conn.execute(
            """INSERT INTO guide (guide_id, kind, title, url, category, status, details_json, origin, added_at,
                                  user_state) VALUES (?,?,?,?,?,'unreviewed','{}','user',?,'saved')""",
            (gid, "video" if vid else "article", title[:300], url, category or guess_category(title), self.clock()))
        self.repo.commit()
        return {**(self.repo.one("SELECT * FROM guide WHERE guide_id=?", (gid,)) or {}), "already": False}

    # ── farming routes ──────────────────────────────────────────────────────
    def _valuer(self, market_id):
        from .farming.route_value import ItemValuer
        return ItemValuer(self.repo, self.h, market_id, self.clock(), FEES,
                          self.house_type(market_id) if market_id else "faction")

    def world(self, map_id: int | None, market_id: str | None, *, level_min: int | None = None,
              level_max: int | None = None, include_unknown_level: bool = True, drops_only: bool = False) -> dict:
        """Maps with positions and the mobs/nodes on them, optionally only mobs in a level range
        (nodes have no level and always pass) and only sources with usable drop data."""
        from .farming.route_value import MIN_COIN_KILLS, MIN_SAMPLE, coin_table, drop_tables, visit_value
        # Levels: what you saw in game (npc_level, from target/mouseover) beats levels reported with
        # sightings, which can be wrong or from before Forever changed a zone. Your own loot records
        # (source addon) come next.
        cte = f"""WITH w AS (SELECT map_id, kind, ref_id, MAX(name) name, COUNT(*) points,
                                 GROUP_CONCAT(DISTINCT source) sources,
                                 COALESCE(MIN(CASE WHEN source='addon' THEN level END), MIN(level)) lo,
                                 COALESCE(MAX(CASE WHEN source='addon' THEN level END), MAX(level)) hi,
                                 MAX(CASE WHEN source='addon' AND level IS NOT NULL THEN 1 ELSE 0 END) own_level
                          FROM world_position {"WHERE map_id=?" if map_id is not None else ""}
                          GROUP BY map_id, kind, ref_id),
                     t AS (SELECT w.map_id, w.kind, w.ref_id, w.name, w.points, w.sources,
                                  COALESCE(l.level_min, w.lo) lo, COALESCE(l.level_max, w.hi) hi,
                                  CASE WHEN l.npc_id IS NOT NULL OR w.own_level=1 THEN 'you' WHEN w.lo IS NOT NULL
                                       THEN 'reported' END level_source
                           FROM w LEFT JOIN npc_level l ON w.kind='npc' AND l.npc_id=w.ref_id),
                     d AS (SELECT DISTINCT CASE WHEN npc_id IS NOT NULL THEN 'npc' ELSE 'object' END kind,
                                  COALESCE(npc_id, object_id) ref_id
                           FROM loot_table_entry WHERE drop_rate IS NOT NULL AND sample_size >= {MIN_SAMPLE}
                           UNION SELECT 'npc', npc_id FROM npc_coin GROUP BY npc_id
                                 HAVING SUM(kills) >= {MIN_COIN_KILLS})"""
        cond, params = ["1=1"], ([map_id] if map_id is not None else [])
        if level_min is not None or level_max is not None:
            lo, hi = level_min if level_min is not None else 0, level_max if level_max is not None else 999
            cond.append("(t.kind != 'npc' OR (t.lo IS NULL AND ?) OR (t.hi >= ? AND t.lo <= ?))")
            params += [1 if include_unknown_level else 0, lo, hi]
        if drops_only:
            cond.append("d.ref_id IS NOT NULL")
        where = " AND ".join(cond)
        maps = self.repo.query(
            f"""{cte.replace("WHERE map_id=?", "")}
                SELECT t.map_id, n.name, SUM(t.points) points, COUNT(*) things,
                       SUM(d.ref_id IS NOT NULL) with_drops, b.left_ IS NOT NULL has_bounds
                FROM t LEFT JOIN d ON d.kind=t.kind AND d.ref_id=t.ref_id
                       LEFT JOIN map_name n ON n.map_id=t.map_id LEFT JOIN map_bounds b ON b.map_id=t.map_id
                WHERE {where} GROUP BY t.map_id ORDER BY n.name IS NULL, n.name, points DESC""",
            params[1:] if map_id is not None else params)
        things = []
        if map_id is not None:
            things = self.repo.query(
                f"""{cte} SELECT t.kind, t.ref_id, t.name, t.points, t.sources, t.lo min_level, t.hi max_level, t.level_source,
                                 d.ref_id IS NOT NULL has_drops
                       FROM t LEFT JOIN d ON d.kind=t.kind AND d.ref_id=t.ref_id
                       WHERE {where} ORDER BY t.points DESC LIMIT 500""", params)
            refs = [(t["kind"], t["ref_id"]) for t in things]
            tables, coins = drop_tables(self.repo, refs), coin_table(self.repo, refs)
            valuer = self._valuer(market_id)
            for t in things:
                key = (t["kind"], t["ref_id"])
                v = visit_value(tables.get(key, []), valuer, coins.get(key))
                t["value_per_visit"] = v["value"] if v["counted"] else None
                t["materials"] = v["materials"][:6]
                t["coin"] = v["coin"]
        return {"maps": maps, "things": things, "market": market_id}

    def farm_route(self, market_id: str | None, map_id: int, refs: list[tuple[str, int]], *, w=None, h=None,
                   speed=None, gather_s=None, kill_s=None) -> dict:
        from .farming.engine import plan_route, route_stops
        from .farming.route_value import coin_table, drop_tables, evaluate
        where = " OR ".join("(kind=? AND ref_id=?)" for _ in refs)
        rows = self.repo.query(f"SELECT kind, ref_id, name, x, y, source FROM world_position WHERE map_id=? AND ({where})",
                               (map_id, *[v for r in refs for v in r]))
        if not rows:
            return {"points": [], "route": None, "note": "no positions for these on this map"}
        # merge sightings that are practically the same spot (within ~1% of the map)
        cells: dict[tuple, dict] = {}
        for p in rows:
            c = cells.setdefault((p["kind"], p["ref_id"], round(p["x"]), round(p["y"])),
                                 {**p, "sightings": 0, "_x": 0.0, "_y": 0.0})
            c["sightings"] += 1
            c["_x"] += p["x"]
            c["_y"] += p["y"]
        pts = []
        for c in cells.values():
            c["x"], c["y"] = round(c.pop("_x") / c["sightings"], 2), round(c.pop("_y") / c["sightings"], 2)
            pts.append(c)
        pts.sort(key=lambda p: -p["sightings"])
        dropped = max(0, len(pts) - 250)
        pts = pts[:250]
        size_source = "you" if w and h else None
        if not (w and h):
            bnd = self.repo.one("SELECT left_, top_, right_, bottom_ FROM map_bounds WHERE map_id=?", (map_id,))
            if bnd:
                w, h = abs(bnd["right_"] - bnd["left_"]), abs(bnd["bottom_"] - bnd["top_"])
                size_source = "Everloot map bounds (player-reported)"
        route = plan_route([(p["x"], p["y"]) for p in pts], map_width_yards=w, map_height_yards=h,
                           speed_yards_per_s=speed)
        if size_source:
            route.setdefault("assumptions", []).append(f"map size {round(w)} x {round(h)} yd from {size_source}")
        if dropped:
            route.setdefault("assumptions", []).append(f"{dropped} rarely-seen spots left out (250 busiest kept)")
        names = {(p["kind"], p["ref_id"]): p["name"] for p in rows if p["name"]}
        ev = evaluate(pts, route, drop_tables(self.repo, refs), self._valuer(market_id), gather_s=gather_s,
                      kill_s=kill_s, speed=speed, names=names, coins=coin_table(self.repo, refs))
        mn = self.repo.one("SELECT name FROM map_name WHERE map_id=?", (map_id,))
        observed = None
        if mn:
            sessions = [x for x in self.farming(market_id)["sessions"] if (x.get("zone") or "") == mn["name"]] \
                if market_id else []
            if sessions:
                gph = sorted(x["gph_net_estimated"] for x in sessions)
                observed = {"zone": mn["name"], "sessions": len(sessions), "median_gph": round(gph[len(gph) // 2])}
        ev["your_sessions_here"] = observed
        stops = route_stops(pts, route["order"], map_width_yards=w, map_height_yards=h)
        return {"points": pts, "route": route, "stops": stops, "raw_sightings": len(rows), "evaluation": ev,
                "market": market_id, "map_id": map_id, "zone": mn["name"] if mn else None,
                "map_yards": [round(w), round(h)] if w and h else None}

    def active_route(self) -> dict | None:
        return self.repo.get_setting("route.active")

    def set_active_route(self, spec: dict | None) -> dict | None:
        """The route shown on the in-game world map (via GoldIntelData.lua). spec: map_id, refs, name."""
        if not spec:
            self.repo.set_setting("route.active", None)
            self.repo.commit()
            return None
        refs = [(str(k), int(v)) for k, v in spec["refs"]][:60]
        mid = int(spec["map_id"])
        d = self.farm_route(None, mid, refs, w=spec.get("w"), h=spec.get("h"), speed=spec.get("speed"))
        if not d.get("route"):
            raise ValueError(d.get("note") or "no positions for that route")
        val = {"map_id": mid, "refs": [list(r) for r in refs], "name": str(spec.get("name") or d.get("zone") or f"map {mid}")[:80],
               "w": spec.get("w"), "h": spec.get("h"), "speed": spec.get("speed"), "set_at": self.clock(),
               "stops": len(d["stops"])}
        self.repo.set_setting("route.active", val)
        self.repo.commit()
        return val

    # ── neutral <-> faction auction house flips ──────────────────────────────
    def house_pairs(self, market_id: str) -> list[tuple[str, str]]:
        """(faction market, neutral market) pairs on the same region and ruleset."""
        m = self.repo.get_market(market_id)
        if not m or m.provisional or not m.ruleset:
            return []
        base = market_id.rsplit(".", 1)[0]          # forever.region.ruleset[.r-realm]: the same realm's houses
        if m.faction == "neutral":
            return [(f"{base}.{f}", market_id) for f in ("alliance", "horde") if self.repo.get_market(f"{base}.{f}")]
        return [(market_id, f"{base}.neutral")]

    def last_scan(self, market_id: str) -> dict | None:
        r = self.repo.one("""SELECT observed_at, source, complete FROM ingest_batch WHERE market_id=? AND status!='failed'
                             AND scope='all' ORDER BY observed_at DESC LIMIT 1""", (market_id,))
        return dict(r) if r else None

    @_shared
    def cross_ah(self, market_id: str, min_roi: float | None = None, limit_items: int = 2000,
                 capital: int | None = None, max_share: float | None = None,
                 plan_filter: dict | None = None) -> dict:
        """capital (copper): units per row are what that much gold buys; also returns a plan that
        splits it across rows (best return per gold first, at most max_share of it per item)."""
        from .flipping.crossah import MIN_ROI
        roi = MIN_ROI if min_roi is None else min_roi
        if capital is not None and capital <= 0:
            capital = None
        today, now = epoch_day(self.clock()), self.clock()
        # The item-by-item evaluation is the slow part and doesn't depend on the cart or the plan
        # settings: reuse it (same prices, same 5 minutes) so a cart change only re-runs the plan.
        import copy
        from .market.analysis import data_token
        # GB-192: and your settings (bump_settings_epoch clears it too)
        memo_key = (self.repo.path, market_id, roi, capital, limit_items, data_token(self.repo), now // 300_000,
                    SETTINGS_EPOCH[0])
        with _MEMO_LOCK:
            hit = _CROSS_MEMO.get(memo_key)
        if hit is not None:                       # _cross_finish changes the rows: it gets its own copy
            pairs_out, opps, reasons, evaluated = copy.deepcopy(hit)
        else:
            pairs_out, opps, reasons, evaluated = self._cross_evaluate(market_id, roi, capital, limit_items, today, now)
            kept = copy.deepcopy((pairs_out, opps, reasons, evaluated))
            with _MEMO_LOCK:
                _CROSS_MEMO.clear()
                _CROSS_MEMO[memo_key] = kept
        out = self._cross_finish(pairs_out, opps, reasons, evaluated, roi, capital, max_share, plan_filter)
        if not out.get("pairs"):
            out["no_pair_reason"] = self.no_pair_reason(market_id)
        return out

    def no_pair_reason(self, market_id: str) -> str:
        """Why a market has no Neutral ⇄ Faction pair, in words (GI-082: a house without a known
        ruleset was called "provisional" even when it wasn't)."""
        m = self.repo.get_market(market_id)
        if not m:
            return "Choose your faction or neutral market in the market selector (top right)."
        if m.provisional:
            return ("This is a provisional Blizzard house: it can't be paired until it's matched to your market "
                    "(that happens by itself after an addon scan of the same house).")
        if not m.ruleset:
            return ("This house's ruleset (Normal, PvP, Hardcore…) isn't known, so its Neutral or faction partner can't be "
                    "found. A scan with the addon at your auction house adds your market by ruleset (e.g. US PvP · Horde): "
                    "pick that one in the market selector, top right.")
        if m.faction not in ("alliance", "horde", "neutral"):
            return "Neutral ⇄ Faction compares an Alliance or Horde house with the Neutral one: choose one of those markets."
        return "No partner house has any data yet: scan both your faction house and a Neutral house (Gadgetzan, Booty Bay, Everlook)."

    def _cross_evaluate(self, market_id, roi, capital, limit_items, today, now):
        import re
        from collections import Counter
        from .flipping.crossah import evaluate_cross
        pairs_out, opps, reasons, evaluated = [], [], Counter(), 0
        models: dict = {}
        tms: dict = {}                                   # market -> TrustModel

        def impact_at(m: str):
            """The market-impact model of the house you sell to (market/impact.py), once per house."""
            if m not in models:
                try:
                    from .market.impact import calibrate
                    models[m] = calibrate(self.repo, m, now)
                except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the page
                    models[m] = None
            return models[m]
        for fac, neu in self.house_pairs(market_id):
            fm = self.repo.get_market(fac)
            info = {"faction_market": fac, "neutral_market": neu, "faction": fm.faction if fm else None,
                    "faction_last_scan": self.last_scan(fac), "neutral_last_scan": self.last_scan(neu)}
            pairs_out.append(info)
            if not self.repo.get_market(neu) or not info["neutral_last_scan"]:
                continue
            info["impact_models"] = {"faction": impact_at(fac), "neutral": impact_at(neu)}
            q = """SELECT item_key FROM price_daily WHERE market_id=? AND day>=?
                   UNION SELECT item_key FROM external_daily WHERE market_id=? AND day>=?"""
            fk = {r["item_key"] for r in self.repo.query(q, (fac, today - 30, fac, today - 30))}
            nk = {r["item_key"] for r in self.repo.query(q, (neu, today - 30, neu, today - 30))}
            both = fk & nk
            qids = {r["item_id"] for r in self.repo.query("SELECT DISTINCT item_id FROM quest_item")}
            keys = self._cross_candidates(fac, neu, both, qids, roi, today, limit_items)
            if len(both) > len(keys):
                reasons["no price gap between the houses worth checking"] += len(both) - len(keys)
            names = self.names(keys)
            from .market.prefetch import scope as _prefetch
            with _prefetch(self.repo, fac, keys, now), _prefetch(self.repo, neu, keys, now):     # GB-048
                for k in keys:
                    evaluated += 1
                    af = analyse_item(self.repo, self.h, fac, k, now, names.get(k))
                    an = analyse_item(self.repo, self.h, neu, k, now, names.get(k))
                    for buy, sell, bf, sf in ((an, af, "neutral", info["faction"]), (af, an, info["faction"], "neutral")):
                        o, why = evaluate_cross(self.repo, buy, sell, buy_faction=bf, sell_faction=sf,
                                                sell_house_type=self.house_type(sell.market_id), fee_model=FEES,
                                                now=now, min_roi=roi, capital=capital, impact=impact_at(sell.market_id))
                        if o:
                            od = o.to_dict()
                            # trust fields (market/quote.py): weakest of the buy leg and the sell leg
                            bm = tms.setdefault(buy.market_id, TrustModel(self.repo, self.h, buy.market_id, now))
                            sm = tms.setdefault(sell.market_id, TrustModel(self.repo, self.h, sell.market_id, now))
                            bm._a.setdefault(k, buy)
                            sm._a.setdefault(k, sell)
                            t = combine_quotes([bm.buy_price(k), sm.sell_price(k)])
                            t.pop("observed_at", None)
                            od.update(t)
                            od["conf"] = min(od["conf"], od["confidence"])
                            opps.append(od)
                        else:
                            for w in why[:1]:
                                reasons[re.sub(r"\s*\((cheapest)[^)]*\)", "", w)] += 1
        return pairs_out, opps, reasons, evaluated

    def _cross_candidates(self, fac: str, neu: str, both: set, qids: set, roi: float, today: int, limit: int) -> list:
        """Which items to evaluate in full. Every item both houses list is screened with its latest
        daily prices: kept if buying at one house's low end (10th percentile / market value: robust
        to a stray 1c listing) and selling at the other's market value, after that house's cut,
        could come anywhere near the minimum return (half of it: the full check uses live listings,
        and prices move). Ordered by rough profit potential (gap per unit x units both houses
        normally list), so the biggest, most tradeable flips are checked first and the item cap, if
        reached, drops the smallest. Items with no daily prices on one side, and quest items, are
        always kept."""
        q = """SELECT item_key, p10_unit, market_value, units_listed FROM (
                 SELECT item_key, p10_unit, market_value, units_listed,
                        ROW_NUMBER() OVER (PARTITION BY item_key ORDER BY day DESC) rn
                 FROM price_daily WHERE market_id=? AND day>=?) WHERE rn=1"""
        lf = {r["item_key"]: r for r in self.repo.query(q, (fac, today - 7))}
        ln = {r["item_key"]: r for r in self.repo.query(q, (neu, today - 7))}
        cut = {m: cut_rate(self.house_type(m)) for m in (fac, neu)}
        need = 1 + roi * 0.5
        scored = []
        for k in both:
            quest = split_item_key(k)[0] in qids
            a, b = lf.get(k), ln.get(k)
            if not a or not b:
                scored.append((0 if quest else 1, 0.0, k))           # can't screen: evaluate it anyway
                continue
            best = 0.0
            for buy, sell, m in ((a, b, neu), (b, a, fac)):
                lo = min(x for x in (buy["p10_unit"], buy["market_value"]) if x) if (buy["p10_unit"] or buy["market_value"]) else None
                hi = sell["market_value"]
                if lo and hi and hi * (1 - cut[m]) >= need * lo:
                    units = min(buy["units_listed"] or 0, sell["units_listed"] or 0) or 1
                    best = max(best, (hi * (1 - cut[m]) - lo) * units)
            if quest or best > 0:
                scored.append((0 if quest else 1, -best, k))
        scored.sort()
        return [k for _, _, k in scored[:max(limit, 1)]]

    def _cross_finish(self, pairs_out, opps, reasons, evaluated, roi, capital, max_share, plan_filter):
        from .flipping.crossah import plan_capital
        from .market.deposits import apply_to_opportunities
        from .money import format_copper
        opps.sort(key=lambda o: -o["profit"])
        apply_to_opportunities(self.repo, opps, market_key="sell_market", units_key="units", fmt=format_copper)
        from .market.expiry import DepositRisk
        from .market.expiry import apply as apply_deposit_risk
        risk = DepositRisk(self.repo, self.clock(), FEES)
        kept = []
        for o in opps:                                   # expected deposit cost at the house you sell to
            iid = split_item_key(o["item_key"])[0]
            # GI-013: an expectation: the expected share sells over the horizon, the rest at vendor price
            sell = risk.sell_through(o["sell_market"], iid, o["units"], o.get("sell_demand"), o.get("sell_cheaper") or 0,
                                     horizon_days=o.get("horizon_days"))
            apply_deposit_risk(o, risk.assess(o["sell_market"], iid, o["units"],
                                              o.get("sell_demand"), o.get("sell_cheaper") or 0),
                               profit_key="profit", cost_key="cost", sell=sell, net_revenue=o["profit"] + o["cost"],
                               units=o["units"], salvage_unit=risk.vendor_sell(iid))
            if o["profit"] <= 0:
                reasons["no expected profit after sell-through and deposits"] += 1
                continue
            kept.append(o)
        opps[:] = kept
        opps.sort(key=lambda o: -o["profit"])
        from .sources import questdb
        ids = {split_item_key(o["item_key"])[0] for o in opps}
        quest = questdb.uses(self.repo, ids, {i: n for i, n in ((split_item_key(o["item_key"])[0], o["name"]) for o in opps)})
        for o in opps:
            u = quest.get(split_item_key(o["item_key"])[0])
            o["quest"] = u
            if u:
                sf = o["direction"].split(" -> ")[1]
                sides = ", ".join(f"{u[k]} {k.title() if k != 'both' else 'either-faction'}" for k in ("alliance", "horde", "both") if u[k])
                lv = (f", levels {u['min_level']}–{u['max_level']}" if u["min_level"] != u["max_level"] else f", level {u['min_level']}") if u["min_level"] else ""
                o["explanation"].append(f"needed for {u['quests']} quest{'s' if u['quests'] != 1 else ''} ({sides}{lv}"
                                        f"{', ' + str(u['repeatable']) + ' repeatable' if u['repeatable'] else ''}) "
                                        f"per QuestieDB quest data")
                if sf in ("alliance", "horde") and u[sf] and not u["horde" if sf == "alliance" else "alliance"]:
                    o["explanation"].append(f"only {sf.title()} quests (plus either-faction ones) ask for it: "
                                            f"buyers at the {sf.title()} house")
        share = min(1.0, max(0.05, max_share)) if max_share else 1.0
        plan_cart = None
        if capital and (plan_filter or {}).get("from_cart"):
            # the plan only spends on what you put in the cart (Neutral/Faction rows), up to each
            # entry's quantity; the page's filters don't apply (you picked these)
            want = {}
            for c in self.repo.get_setting("cart") or []:
                if c.get("group", "cross") == "cross":
                    want[(str(c["id"]), f"{c['from']} -> {c['to']}")] = (int(c["q"]), c.get("name") or "")
            chosen = []
            for o in opps:
                q = want.get((o["item_key"], o["direction"]))
                if not q:
                    continue
                tiers, left = [], q[0]
                for unit, qty in o.get("tiers") or []:
                    if left <= 0:
                        break
                    tiers.append((unit, min(qty, left)))
                    left -= min(qty, left)
                chosen.append({**o, "tiers": tiers})
            found = {(o["item_key"], o["direction"]) for o in chosen}
            plan_cart = {"items": len(want), "used": len(chosen),
                         "missing": [{"item_key": k[0], "direction": k[1], "name": v[1]}
                                     for k, v in want.items() if k not in found]}
            plan = plan_capital(chosen, capital, share)
        else:
            plan = plan_capital([o for o in opps if _passes(o, plan_filter or {})], capital, share) if capital else None
        if plan:
            by = {(o["item_key"], o["direction"]): o for o in opps}
            for r in plan["rows"]:
                o = by.get((r["item_key"], r["direction"]))
                if o:
                    iid = split_item_key(o["item_key"])[0]
                    sell = risk.sell_through(o["sell_market"], iid, r["units"], o.get("sell_demand"),
                                             o.get("sell_cheaper") or 0, horizon_days=o.get("horizon_days"))
                    apply_deposit_risk(r, risk.assess(o["sell_market"], iid, r["units"],
                                                      o.get("sell_demand"), o.get("sell_cheaper") or 0),
                                       profit_key="profit", cost_key="cost", explanation_key=None, assumptions_key=None,
                                       sell=sell, net_revenue=r["profit"] + r["cost"], units=r["units"],
                                       salvage_unit=risk.vendor_sell(iid))
            plan["rows"].sort(key=lambda r: -r["profit"])
            plan["profit"] = sum(r["profit"] for r in plan["rows"])
        for o in opps:
            o.pop("tiers", None)
        return {"pairs": pairs_out, "opportunities": opps, "evaluated": evaluated, "min_roi": roi,
                "capital": capital, "plan": plan, "plan_cart": plan_cart, "quest_data": self.repo.get_setting("questdb_sync") or None,
                "rejection_reasons": [{"reason": r, "count": n} for r, n in reasons.most_common(6)],
                "fees": {"cut_rate": FEES.cut_rate}}

    def capital_plan(self, market_id: str, strategy: str, rules: CapitalRules) -> dict:
        from .flipping.engine import FlipOpportunity
        f = self.flips(market_id, strategy)
        import dataclasses
        fields = {x.name for x in dataclasses.fields(FlipOpportunity)}   # rows carry extra keys (deposits, demotion)
        opps = [FlipOpportunity(**{k: v for k, v in o.items() if k in fields}) for o in f["opportunities"]]
        allocs, summ = allocate(opps, rules)
        out = [dict(a.__dict__) for a in allocs]
        _copy_trust(out, {o["item_key"]: o for o in f["opportunities"]}, lambda a: a.get("item_key"))
        return {"allocations": out, "summary": summ, "strategy": strategy}

    # ── crafting ────────────────────────────────────────────────────────────
    def _providers(self, market_id: str, method: str, user_costs: dict[int, int] | None = None, recipes=None):
        """Reagents: the cheapest way to get each one (vendor or AH); when it isn't listed now, its
        30-day median; when it can't be bought at all but you can make it, its own material cost.
        Outputs: the current market value, else the 30-day median. Each line says which was used."""
        now = self.clock()
        model = TrustModel(self.repo, self.h, market_id, now)      # one trust model: buy and sell sides (market/quote.py)
        vendor = VendorProvider(self.repo.vendor_buy_prices())
        hist = HistoricalProvider(self.h, market_id, now, model=model)
        # buying: live listings as they are; not current -> max(median, last seen), flagged (GI-002, GI-003)
        buyq = BuyQuoteProvider(self.h, market_id, now, model=model)
        if method == "historical":
            # the median by choice; crafting/safeguards.py warns when today's price is 1.25x+ it (GI-042)
            buy = Cheapest([vendor, FirstAvailable([hist, buyq])])
        elif method == "user":
            buy = FirstAvailable([UserCostProvider(user_costs or {}), Cheapest([vendor, buyq])])
        else:
            buy = Cheapest([vendor, buyq])
        reag = FirstAvailable([buy, CraftedCost(buy, recipes)]) if recipes else buy
        # selling: outlier-guarded live value; not current -> min(median, last seen), flagged
        return reag, SellQuoteProvider(self.h, market_id, now, model=model)

    @_shared
    def crafting(self, market_id: str, *, character_id: int | None = None, method: str = "current",
                 capital: int | None = None, user_costs: dict[int, int] | None = None, budget: int | None = None,
                 sell_days: int = 3, max_share: float = 0.5, use_held: bool = True,
                 plan_profession: str | None = None, max_crafts: int | None = None,
                 include_unverified: bool = False, exclude: set[int] | None = None,
                 prefer: set[int] | None = None, include_unlisted: bool = False, catalog: bool = False) -> dict:
        """catalog: also rank the shared recipe database's recipes (recipe_catalog, from the data repo)
        that no character of yours has shown the addon (the `recipe` table holds only those the addon
        captured from an open profession window). Every row says `known` (one of your characters knows
        it) and `recipe_source` ("addon" captured, "catalog" from the shared database). Crafted
        materials are still costed only through the recipes you have, and the budget plan only plans
        recipes you know."""
        own = self.repo.recipes()
        recipes = own
        if catalog:
            have = {r.recipe_id for r in own}
            recipes = own + [r for r in self._catalog_recipes() if r.recipe_id not in have]
        known_any = self.repo.known_recipe_ids()
        if character_id:
            known = self.repo.known_recipe_ids(character_id)
            recipes = [r for r in recipes if r.recipe_id in known]
        reag, out = self._providers(market_id, method, user_costs, recipes=own)
        res = rank(self.repo, self.h, recipes, market_id=market_id, now=self.clock(), reagent_prices=reag,
                   output_prices=out, fee_model=FEES, house_type=self.house_type(market_id), capital=capital)
        src = {r.recipe_id: ("catalog" if r.source == CATALOG_SOURCE else "addon") for r in recipes}
        mine = {r.recipe_id for r in own}
        seen_rows: set[int] = set()
        for lst in res.values():
            for r in lst if isinstance(lst, list) else []:
                if isinstance(r, dict) and "recipe_id" in r and id(r) not in seen_rows:
                    seen_rows.add(id(r))
                    rid = r["recipe_id"]
                    r["recipe_source"] = src.get(rid, "addon")
                    # captured by the addon = a character of yours had it in a profession window
                    r["known"] = rid in known_any or rid in mine
        res["catalog"] = {"included": catalog, "recipes": sum(1 for v in src.values() if v == "catalog"),
                          "yours": sum(1 for v in src.values() if v == "addon")}
        names = self.names({str(x["item_id"]) for r in res["all"] for x in r["reagents"] + r["outputs"]})
        res["item_names"] = names
        res["method"] = method
        res["recipes_considered"] = len(recipes)
        if budget and budget > 0:
            from .crafting.budget import plan as budget_plan
            held: dict[int, int] = {}
            held_by: dict[int, dict[str, int]] = {}
            # only characters who can trade at this market count (GB-176: another realm's or faction's bags
            # and recipes made the plan under-buy and propose crafts that can't be done here); per
            # character, not per name (GB-096: two "Grukk"s on two realms were added together)
            here_chars = self.characters_at(market_id)
            label = self._char_labels()
            if use_held:
                for r in self.repo.query(
                        """SELECT s.item_id, s.character_id cid, SUM(s.quantity) q FROM inventory_snapshot s
                           JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                                 WHERE location IN ('bags','bank') GROUP BY character_id, location) m
                             ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                           WHERE (? IS NULL OR s.character_id=?) GROUP BY s.item_id, s.character_id""", (character_id, character_id)):
                    if character_id is None and r["cid"] not in here_chars:
                        continue
                    held[r["item_id"]] = held.get(r["item_id"], 0) + r["q"]
                    held_by.setdefault(r["item_id"], {})[label.get(r["cid"], str(r["cid"]))] = r["q"]
            pool = [r for r in res["all"] if (not plan_profession or r["profession"] == plan_profession)
                    and r.get("known", True)]          # never plan a craft none of your characters can make
            impact = self._shrink_and_impact(market_id, pool)
            bp = budget_plan(self.repo, self.h, market_id, self.clock(), pool, budget,
                             sell_days=sell_days, max_share=max_share, held=held, names=names, max_crafts=max_crafts,
                             include_unverified=include_unverified, exclude=exclude, prefer=prefer, impact=impact,
                             deposit_risk=_deposit_risk(self.repo, self.clock()), include_unlisted=include_unlisted)
            # who crafts what (characters that know the recipe; the one you picked first), and so
            # where each material has to go
            knows: dict[int, list[str]] = {}
            for r in self.repo.query("SELECT cr.recipe_id, c.name, c.character_id FROM character_recipe cr "
                                     "JOIN character c USING (character_id) ORDER BY c.name"):
                if r["character_id"] != character_id and r["character_id"] not in here_chars:
                    continue
                lst = knows.setdefault(r["recipe_id"], [])
                nm = label.get(r["character_id"], r["name"])
                if r["character_id"] == character_id:
                    lst.insert(0, nm)
                else:
                    lst.append(nm)
            crafter = {}
            for c in bp["crafts"]:
                c["crafters"] = knows.get(c["recipe_id"], [])
                c["crafter"] = c["crafters"][0] if c["crafters"] else None
                crafter[c["name"]] = c["crafter"]
            for m in bp["shopping"]:
                m["send_to"] = sorted({crafter.get(f["recipe"]) for f in m.get("for", []) if crafter.get(f["recipe"])})
                m["held_by"] = held_by.get(m["item_id"], {})
            res["budget_plan"] = bp
        # per profession: how many recipes landed where, and the prices most often missing
        import re as _re
        from collections import Counter
        prof: dict[str, dict] = {}
        miss = Counter()
        miss_prof: dict[int, set] = {}
        for r in res["all"]:
            p = prof.setdefault(r["profession"], {"profession": r["profession"], "recipes": 0, "profitable": 0,
                                                  "unprofitable": 0, "missing_prices": 0})
            p["recipes"] += 1
            if not r["complete"]:
                p["missing_prices"] += 1
                for m in r["missing"]:
                    hit = _re.search(r"(\d+)$", m)
                    if hit:
                        miss[int(hit.group(1))] += 1
                        miss_prof.setdefault(int(hit.group(1)), set()).add(r["profession"])
            elif (r["profit"] or 0) > 0:
                p["profitable"] += 1
            else:
                p["unprofitable"] += 1
        res["by_profession"] = sorted(prof.values(), key=lambda p: p["profession"])
        top = miss.most_common(15)
        mnames = self.names({str(i) for i, _ in top})
        res["missing_items"] = [{"item_id": i, "name": mnames.get(str(i)), "recipes": n,
                                 "professions": sorted(miss_prof[i])} for i, n in top]
        return res

    def _catalog_recipes(self) -> list:
        """The shared recipe database (recipe_catalog) as Recipes: those that make an item, of a
        profession this app knows (source CATALOG_SOURCE, verification "catalog")."""
        import json as _json
        import logging
        import math

        from .crafting.profit import Output, Reagent, Recipe
        log = logging.getLogger("goldintel.services")
        profs = {r["name"].lower(): r["name"] for r in self.repo.query("SELECT name FROM profession")}
        out = []
        for r in self.repo.query("SELECT recipe_id, name, profession, reagents, makes_item, makes_qty FROM recipe_catalog "
                                 "WHERE makes_item IS NOT NULL ORDER BY recipe_id"):
            prof = profs.get((r["profession"] or "").lower())
            if not prof:
                continue                       # e.g. Poisons: not a profession the Crafting page prices
            try:
                reag = tuple(Reagent(int(i), int(q)) for i, q in _json.loads(r["reagents"] or "[]"))
            except (TypeError, ValueError):
                log.warning("recipe catalog: recipe %s has unreadable reagents; skipped", r["recipe_id"])
                continue
            if not reag:
                continue
            qty = float(r["makes_qty"] or 1)
            out.append(Recipe(int(r["recipe_id"]), r["name"], prof, reag,
                              (Output(int(r["makes_item"]), max(1, math.floor(qty)), max(1, math.ceil(qty)), qty),),
                              None, CATALOG_SOURCE, "catalog"))
        return out

    def _shrink_and_impact(self, market_id: str, pool: list[dict]) -> dict | None:
        """Budget plan inputs: demand borrowed from other houses for thin outputs (market/shrinkage.py),
        and this house's market-impact model (market/impact.py)."""
        from .market.impact import calibrate
        from .market.shrinkage import Shrinker
        now = self.clock()
        sh = Shrinker(self.repo, market_id, now)
        n = 0
        for r in pool:
            if not r["complete"] or (r["profit"] or 0) <= 0 or not r["outputs"] or n >= 150:
                continue
            d = r.get("demand_sizing", r["liquidity_units_per_day"])
            if not d or d < 1:                       # thin or unknown here
                n += 1
                own = None
                if r["liquidity_units_per_day"] is not None:
                    own = {"units_per_day": r["liquidity_units_per_day"], "lo80": r.get("demand_lo80"),
                           "label": r.get("demand_trust"), "span_days": None}
                est = sh.demand(str(r["outputs"][0]["item_id"]), own=own, own_given=True)
                if est.get("prior"):
                    r["demand_shrunk"] = est
        try:
            return calibrate(self.repo, market_id, now)
        except Exception:  # noqa: BLE001 - impact is an adjustment, never a reason to fail the plan
            return None

    # ── market signals: shortage, supply flow, dips, borrowed strength (market/watch.py, flow.py, shrinkage.py)
    SIGNAL_TRUST_ROWS = 500        # rows of a signal list that get per-row trust fields (a dashboard table shows 500)

    def _signal_trust(self, market_id: str, rows: list[dict], rough=lambda x: False) -> None:
        """Trust fields on Intel signal rows (P3-03): the item's price quote (conf, age, basis, flags) and
        `estimate` (a signal is a projection), `rough` where the signal's own data is rough. Rows past
        SIGNAL_TRUST_ROWS get `estimate` alone (the UI then says "Unrated")."""
        tm = TrustModel(self.repo, self.h, market_id, self.clock())
        for i, x in enumerate(rows):
            if i < self.SIGNAL_TRUST_ROWS:
                t = tm.sell_price(x["item_key"]).fields()
                t["flags"] = t["flags"] + ["estimate"] + (["rough"] if rough(x) else [])
                x.update(t)
            else:
                x.update(conf=None, age=None, basis=None, flags=list(x.get("flags") or []) + ["estimate"])

    @_shared                                   # GB-050: 1.5 s warm, it wasn't kept
    def signals_shortage(self, market_id: str) -> dict:
        from .market.watch import shortage
        out = shortage(self.repo, self.h, market_id, self.clock())
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"], lambda x: x.get("demand_trust") in ("rough", "poor"))
        return out

    def signals_flow(self, market_id: str, flag: str | None = None, days: int = 3) -> dict:
        from .market.flow import summary
        out = summary(self.repo, market_id, self.clock(), days=days, flag=flag)
        nm = self.names({x["item_key"] for x in out["items"]})
        for x in out["items"]:
            x["name"] = nm.get(x["item_key"])
            x["flow_flags"] = list(x.get("flags") or [])       # dump / supply building / draining
        tm = TrustModel(self.repo, self.h, market_id, self.clock())
        for i, x in enumerate(out["items"]):                    # `flags` stays the flow flags (the UI reads both)
            if i < self.SIGNAL_TRUST_ROWS:
                q = tm.sell_price(x["item_key"])
                x.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, basis=q.basis,
                         trust_flags=list(q.flags) + ["estimate"] + (["rough"] if (x.get("pairs") or 0) < 3 else []))
            else:
                x.update(conf=None, age=None, basis=None, trust_flags=["estimate"])
        return out

    def signals_dips(self, market_id: str, include_declining: bool = False) -> dict:
        from .market.watch import dips
        cut = cut_rate(self.house_type(market_id))
        out = dips(self.repo, self.h, market_id, self.clock(), cut=cut, include_declining=include_declining)
        nm = self.names({x["item_key"] for x in out["items"] + out["declining"]})
        for x in out["items"] + out["declining"]:
            x["name"] = nm.get(x["item_key"])
        self._signal_trust(market_id, out["items"] + out["declining"], lambda x: bool(out.get("rough")))
        return out

    def item_signals(self, market_id: str, item_key: str) -> dict:
        """Item page: supply in/out, borrowed-strength price and demand, and what selling more costs."""
        from .market.flow import item_flow
        from .market.impact import calibrate, line
        from .market.shrinkage import Shrinker
        now = self.clock()
        a = analyse_item(self.repo, self.h, market_id, item_key, now)
        sh = Shrinker(self.repo, market_id, now)
        own_d = a.demand if a.demand.get("method") == "lifecycle_v2" else None
        demand = sh.demand(item_key, own=own_d, own_given=True)
        price = sh.price(item_key, own_value=a.market_value if a.live else None)
        model = calibrate(self.repo, market_id, now)
        v = (own_d or {}).get("units_per_day") or demand.get("units_per_day")
        value = price.get("value") or a.market_value
        cut = cut_rate(self.house_type(market_id))
        sizes = []
        if v and value:
            for q in sorted({1, max(1, round(v * 0.25)), max(1, round(v)), max(1, round(v * 4))}):
                ln = line(value * (1 - cut), q, model, v, 1)
                sizes.append({"units": q, "discount": ln["pct"], "cost": ln["cost"],
                              "net_each": round(value * (1 - cut) * (1 - (ln["pct"] or 0)))})
        return {"flow": item_flow(self.repo, market_id, item_key, now), "price": price, "demand": demand,
                "impact": {"model": model, "per_day": v, "value": value, "sizes": sizes,
                           "basis": model["basis"] + ("; selling over 1 day into the estimated sales" if sizes else
                                                      "; no sales estimate here or elsewhere: impact not estimated")}}

    BUNDLED_WAIT_S = 3.0           # how long the planner waits for the bundled recipe snapshot to import
    LEVEL_PROFESSIONS = ["Alchemy", "Blacksmithing", "Cooking", "Enchanting", "Engineering", "First Aid",
                         "Leatherworking", "Mining", "Tailoring", "Poisons"]

    def leveling(self, market_id: str, character_id: int | None, profession: str, target: int, *,
                 current: int | None = None, known_only: bool = False, credit: str = "vendor",
                 exclude: set[int] | None = None, objective: str = "gold") -> dict:
        """Cheapest expected route to `target` over every recipe of the profession (the Forever recipe
        database), whether or not the character has the profession. `current` defaults to the
        character's skill in it, else 1. credit: what made items are worth to you — "none", "vendor"
        (always sellable) or "ah" (AH value after the cut, never below vendor). objective: "gold"
        (cheapest), "crafts" (fewest crafts) or "balanced" (see levelguide.route)."""
        import json as _json

        from .crafting.levelguide import MINING_NODES_SOURCE, Candidate, mining_nodes, route
        from .crafting.profit import Output, Reagent, Recipe
        exclude = set(exclude or ())
        rows = self.repo.query("SELECT * FROM recipe_catalog WHERE lower(profession)=lower(?)", (profession,))
        prof_row = None
        if character_id:
            pid = self.repo.profession_id(profession)
            prof_row = next((p for p in self.repo.character_professions(character_id) if p["profession_id"] == pid), None)
        start = current if current is not None else (prof_row["skill"] if prof_row else 1)
        start = max(1, int(start))
        base = {"profession": profession, "current": start, "has_profession": bool(prof_row),
                "professions": self.LEVEL_PROFESSIONS, "recipes_in_database": len(rows)}
        if not rows:
            # never download inside the request (GI-053): a background download, and this page says so
            from .sources import catalog_fetch
            err, fetching = catalog_fetch.request_recipe_catalog(self.repo, now=self.clock)
            if fetching and catalog_fetch.bundled_meta():
                # the bundled snapshot takes well under a second: wait for it rather than say "downloading"
                catalog_fetch.wait(str(getattr(self.repo, "path", "")), self.BUNDLED_WAIT_S)
                fetching = catalog_fetch.downloading(str(getattr(self.repo, "path", "")))
            rows = self.repo.query("SELECT * FROM recipe_catalog WHERE lower(profession)=lower(?)", (profession,))
            base["recipes_in_database"] = len(rows)
            if not rows and fetching:
                return {**base, "plan": None, "downloading": True,
                        "note": "Downloading the recipe database from the shared data repo in the background "
                                "(usually under a minute): refresh this page shortly."}
        bundled = self.repo.get_setting("recipes.bundled")
        if rows and bundled and not self.repo.get_setting("hub.recipes_sha"):
            base["recipe_source"] = {"kind": "bundled", "build": bundled.get("build"),
                                     "generated_at": bundled.get("generated_at"),
                                     "note": "Recipe database: the snapshot that came with the app (client build "
                                             f"{bundled.get('build') or '?'}). The shared data repo sync replaces it "
                                             "with the current one when it runs."}
        if not rows:
            return {**base, "plan": None, "note": (err + ". " if err else "") +
                    "The recipe database comes from the shared data repo (Settings → Shared data); try again in a few minutes."}
        if target <= start:
            return {**base, "plan": None, "note": f"Already at {start}: pick a higher target."}
        known = self.repo.known_recipe_ids(character_id) if character_id else set()
        overrides = {int(k): v for k, v in (self.repo.get_setting("recipe_band_overrides") or {}).items()}
        trainer = {(r["name"] or "").lower(): r for r in self.repo.query(
            "SELECT * FROM trainer_service WHERE lower(profession)=lower(?)", (profession,))}
        cat_items = {r["item_id"]: r for r in self.repo.query("SELECT * FROM catalog_item")}
        # prices: vendor (seen in game, else the client's price for standard trade supplies), AH, or
        # what you'd spend making it yourself (bolts, tubes, motes...)
        vend = dict(self.repo.vendor_buy_prices())
        for iid in TRADE_SUPPLIES | POISON_SUPPLIES:
            ci = cat_items.get(iid)
            if iid not in vend and ci and ci["buy"]:
                vend[iid] = (ci["buy"], "usual vendor price (client data)", None)
        from .crafting.valuation import Cheapest, CraftedCost, FirstAvailable, VendorProvider
        now = self.clock()
        model = TrustModel(self.repo, self.h, market_id, now)
        # materials: live, else max(median, last seen <= 14 days), flagged (market/quote.py; GI-002/043)
        buyq = BuyQuoteProvider(self.h, market_id, now, model=model, last_seen_alone=True)
        buy = Cheapest([VendorProvider(vend), buyq])
        all_cat = self.repo.query("SELECT recipe_id, name, profession, reagents, makes_item, makes_qty FROM recipe_catalog "
                                  "WHERE makes_item IS NOT NULL")
        as_recipes = [Recipe(r["recipe_id"], r["name"], r["profession"],
                             tuple(Reagent(i, q) for i, q in _json.loads(r["reagents"])),
                             (Output(r["makes_item"], 1, 1, r["makes_qty"] or 1),)) for r in all_cat]
        reag = FirstAvailable([buy, CraftedCost(buy, as_recipes)])
        sell_side = SellQuoteProvider(self.h, market_id, now, model=model)
        mats_side = SellQuoteProvider(self.h, market_id, now, model=model, last_seen_alone=True)
        cut = cut_rate(self.house_type(market_id))
        item_info = self.repo.items({i for r in rows for i, _ in _json.loads(r["reagents"])}
                                    | {r["makes_item"] for r in rows if r["makes_item"]}
                                    | {r["teach_item"] for r in rows if r["teach_item"]})

        def vendor_sell(i):
            return (item_info.get(i) or {}).get("vendor_sell") or (cat_items.get(i) or {}).get("sell") or 0

        made_value = self._leveling_made_values(market_id, character_id, profession, cut, sell_side, item_info,
                                                cat_items, vendor_sell, mats_side)
        cands, excluded, price_src = [], [], {}
        for r in rows:
            rid = r["recipe_id"]
            if rid in exclude:
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "you removed it"})
                continue
            if (r.get("cooldown_ms") or 0) >= 10 * 60_000:
                excluded.append({"recipe_id": rid, "name": r["name"],
                                 "why": f"on a {r['cooldown_ms'] / 3_600_000:g} h cooldown: can't be used to level"})
                continue
            if known_only and rid not in known and r["learn"] != "auto":     # auto: comes with the profession
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "not known by this character"})
                continue
            o, y, g, gr = r["orange"], r["yellow"], r["green"], r["grey"]
            est = False
            t = trainer.get((r["name"] or "").lower())
            if rid in overrides:
                o, y, g, gr = overrides[rid]
            elif r["learn"] == "trainer" and t and t["req_skill"] is not None:
                o = t["req_skill"]
            if o is None:
                # learn skill unknown (trainer recipes): auto-learned ones come with the profession;
                # otherwise assume yellow, never earlier (a guess below it routed recipes you can't learn yet)
                o, est = (1, False) if r["learn"] == "auto" else (y, True)
            if y >= 0 and o > y:
                o = y
            reagents = [(int(i), int(q)) for i, q in _json.loads(r["reagents"])]
            cost, missing = 0, []
            for i, q in reagents:
                pp = reag.price(i)
                if pp is None:
                    missing.append(i)
                    continue
                cost += pp.value * q
                qt = getattr(pp, "quote", None)
                price_src[i] = {"unit": pp.value, "method": pp.method, "source": pp.source,
                                "basis": qt.basis if qt else pp.method, "conf": pp.confidence,
                                "age": qt.age_s if qt else None, "flags": list(qt.flags) if qt else [],
                                "label": qt.label if qt else None, "quote": qt.to_dict() if qt else None}
            if missing:
                excluded.append({"recipe_id": rid, "name": r["name"], "why": "no price for "
                                 + ", ".join(self._iname(i, item_info, cat_items) for i in missing), "missing": missing})
                continue
            value = 0
            if r["makes_item"] and credit in ("de", "best"):
                value = made_value(r["makes_item"], r["makes_qty"] or 1, credit)["credit"]
            elif r["makes_item"] and credit != "none":
                qty = r["makes_qty"] or 1
                v = vendor_sell(r["makes_item"])
                if credit == "ah":
                    sp = sell_side.price(r["makes_item"])
                    if sp:
                        v = max(v, int(sp.value * (1 - cut)))
                value = int(v * qty)
            learn, lcost, lnote = r["learn"], 0, None
            if rid in known:
                learn = "known"
            elif learn == "item":
                ip = buyq.price(r["teach_item"])
                name = self._iname(r["teach_item"], item_info, cat_items)
                if ip is None:
                    excluded.append({"recipe_id": rid, "name": r["name"],
                                     "why": f"learned from {name}, which isn't on the AH (drop, vendor or quest)"})
                    continue
                lcost, lnote = ip.value, f"{name} (AH, needs skill {r['teach_skill'] or '?'})"
            elif learn == "trainer":
                if t and t["cost"]:
                    lcost = t["cost"]
                lnote = (f"trainer, skill {t['req_skill']}" if t and t["req_skill"] is not None
                         else "trainer" + (" (learn skill estimated: open the trainer once to confirm)" if est else ""))
            elif learn == "auto":
                lnote = "learned with the profession"
            try:
                bands = SkillBands(o, y, g, gr)
            except Exception:  # noqa: BLE001
                continue
            cands.append(Candidate(rid, r["name"], bands, cost, value, learn, lcost, lnote, est, tuple(reagents),
                                   (r["makes_item"], r["makes_qty"]) if r["makes_item"] else None))
        mining, poisons = profession.lower() == "mining", profession.lower() == "poisons"
        plan = route(cands, start, target, objective=objective, gather=mining_nodes() if mining else None,
                     ranks=[] if poisons else None)
        makes = {c.recipe_id: c.makes for c in cands}
        sold_cap = None
        if credit in ("ah", "best") and plan.get("legs"):
            plan, sold_cap = self._leveling_demand_cap(market_id, model, cut, cands, plan, start, target, credit,
                                                       made_value, vendor_sell, sell_side, objective, mining, poisons)
        for leg in plan["legs"]:
            mk = makes.get(leg["recipe_id"]) if leg.get("kind") == "craft" else None
            if mk and mk[0]:
                leg["made"] = made_value(mk[0], mk[1] or 1, credit)
                if sold_cap and mk[0] in sold_cap:
                    leg["made"]["sell_through"] = sold_cap[mk[0]]
                    leg["made"]["credit"] = leg["credit_per_craft"]
                leg["made"]["counted"] = min(leg["credit_per_craft"], leg["cost_per_craft"])
        if sold_cap is not None:
            plan["sell_through"] = [{"item_id": i, "name": self._iname(i, item_info, cat_items), **v}
                                    for i, v in sorted(sold_cap.items(), key=lambda kv: -kv[1]["units"])]
        ids = set(plan["shopping"]) | {m for e in excluded for m in e.get("missing", [])}
        names = {str(i): self._iname(i, item_info, cat_items) for i in ids}
        shopping = []
        for i, q in sorted(plan["shopping"].items(), key=lambda kv: -(price_src.get(kv[0], {}).get("unit", 0) * kv[1])):
            ps = price_src.get(i, {})
            src = ("vendor" if ps.get("method") == "vendor" else
                   "craft it" if ps.get("method") == "crafted_cost" else "AH")
            line = {"item_id": i, "name": names.get(str(i)), "qty": q, "buy": int(-(-q // 1)),
                    "unit": ps.get("unit"), "cost": round((ps.get("unit") or 0) * q), "source": src,
                    "basis": ps.get("basis"), "conf": ps.get("conf"), "age": ps.get("age"),
                    "flags": list(ps.get("flags") or []), "label": ps.get("label"), "quote": ps.get("quote")}
            if src == "AH":
                # the real cost of that many: walk the live listings (GI-043); else say how many there are
                w = model.walk(i, line["buy"])
                line["listed_now"] = w["available"]
                if w["total"] is not None:
                    line.update(cost=w["total"], avg=w["avg"], max_unit=w["max_unit"], depth_ok=True)
                else:
                    line.update(depth_ok=False, estimate=True,
                                note=(f"only {w['available']} available now: the cost is unit x qty, an estimate"
                                      if w["listed_now"] else "not listed now: " + (ps.get("label") or "estimate")))
                    line["flags"].append("short_depth" if w["listed_now"] else "not_listed")
            shopping.append(line)
        held = {}
        if character_id:
            # what the selected leveller holds (GB-095): their own bags and bank, not every character's
            for r in self.repo.query("""SELECT s.item_id, SUM(s.quantity) q FROM inventory_snapshot s
                    JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                          WHERE location IN ('bags','bank') AND character_id=? GROUP BY character_id, location) m
                      ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                    WHERE s.character_id=?
                    GROUP BY s.item_id""", (character_id, character_id)):
                held[r["item_id"]] = r["q"]
        for sh in shopping:
            sh["have"] = held.get(sh["item_id"], 0)
        alternatives = sorted(({"recipe_id": c.recipe_id, "name": c.name, "bands": [c.bands.orange, c.bands.yellow,
                                c.bands.green, c.bands.grey], "cost": c.cost, "credit": c.credit, "learn": c.learn}
                               for c in cands), key=lambda a: (a["bands"][1], a["cost"]))
        excluded.sort(key=lambda e: e["name"])
        return {**base, "plan": plan, "shopping": shopping, "excluded": excluded, "alternatives": alternatives,
                "credit": credit, "known_only": known_only, "removed": sorted(exclude), "objective": objective,
                "profession_note": (
                    "Mining levels mostly by mining nodes; smelting gives points only where Forever's data says so. "
                    "Where no smelt gives a point the route says which nodes to mine (" + MINING_NODES_SOURCE + "): "
                    "mining costs no gold, only time, so those steps have no cost or craft count."
                    if mining else
                    "Poisons: Rogues only, from level 20 (the poisons quest). No trainer ranks: in Classic the skill cap "
                    "is 5 × your level, so you can't out-level your character. Reagents come from poison suppliers "
                    "(priced at the client's vendor price)." if poisons else None),
                "assumptions": [
                    {"gold": "route: the cheapest expected recipe for each skill point",
                     "crafts": "route: the fewest expected crafts for each skill point (cost breaks ties)",
                     "balanced": "route: for each point, each recipe's cost relative to the cheapest and its crafts "
                                 "relative to the fewest, added; the lowest sum wins"}[objective],
                    "skill-up chance: orange 100%, then (grey - skill) / (grey - yellow) until grey (the Classic formula); "
                    "thresholds are WoW: Forever's own (client data)",
                    "costs are expected values: luck changes how many crafts each point takes",
                    {"none": "made items are counted as worth nothing",
                     "vendor": "made items are counted at their vendor price (you can always sell them there)",
                     "ah": "made items are counted at their AH value after the cut, for the share of the units the plan "
                           "makes that is expected to sell there (the item's demand and what's listed cheaper; your own "
                           "auctions of it when there are enough); the rest at the vendor price, and only the vendor "
                           "price without demand evidence",
                     "de": "made weapons and armour (uncommon or better) are counted at the expected value of "
                           "disenchanting them: each material's average yield x its price here (after the AH cut "
                           "unless you'd keep them for Enchanting); items that don't disenchant count as nothing",
                     "best": "each made item is counted at the best of vendor, AH (after the cut, for the share expected "
                             "to sell; the rest at the vendor price) and disenchant"}[credit],
                    "a made item's credit only lowers its craft's cost to zero: profit from selling it isn't counted"
                    if credit != "none" else "made items are kept: no credit",
                    "materials not on a vendor or the AH can't be priced, so recipes needing them are left out",
                ]}

    def _leveling_demand_cap(self, market_id, model, cut, cands, plan, start, target, credit, made_value,
                             vendor_sell, sell_side, objective, mining, poisons):
        """ENG-011: the AH credit for made items, capped by the expected sell-through of the units the
        plan makes (crafting/plancredit.py). Plans again with those credits, then reprices the shown plan
        for the units it makes. Returns (plan, {item: sell-through row})."""
        from .crafting import plancredit
        from .crafting.levelguide import mining_nodes, route
        from .crafting.madecredit import pick
        from .market.expiry import DepositRisk, cheaper_units
        risk = DepositRisk(self.repo, self.clock(), FEES)
        ah_cache: dict = {}

        def ah_each(i):
            if i not in ah_cache:
                sp = sell_side.price(i)
                ah_cache[i] = (int(sp.value * (1 - cut)), sp.value) if sp and sp.value else (None, None)
            return ah_cache[i][0]

        def sell_through(i, n):
            ah_each(i)
            gross = ah_cache[i][1]
            try:
                a = model.analysis(i)
                cheaper = cheaper_units(model.listings(i), gross) if gross else 0
                return risk.sell_through(market_id, i, n, a.demand, cheaper)
            except Exception as e:  # noqa: BLE001 - no demand data: counted as unknown (vendor only)
                return {"fraction": None, "source": None, "basis": f"demand not available ({e})"}

        def credits(caps):
            out = {}
            for c in cands:
                if not c.makes or not c.makes[0] or c.kind != "craft":
                    continue
                item, q = c.makes[0], c.makes[1] or 1
                row = caps.get(item)
                if row is None:
                    continue
                exp_ah = int(row["each"] * q)
                if credit == "ah":
                    out[c.recipe_id] = exp_ah
                else:
                    d = made_value(item, q, "best")
                    out[c.recipe_id] = pick("best", (d["vendor"] or {}).get("value"), exp_ah,
                                            d["de"]["value"], de_ok=d["de"].get("credited", False))[1]
            return out

        made = plancredit.units_made(plan["legs"], {c.recipe_id: c.makes for c in cands})
        guess = dict(made)
        for c in cands:                          # products the first plan didn't use: at least a craft a point
            if c.makes and c.makes[0] and c.makes[0] not in guess and c.kind == "craft":
                lo, hi = max(start, c.bands.orange), min(target, c.bands.grey)
                guess[c.makes[0]] = max(guess.get(c.makes[0], 0), (c.makes[1] or 1) * max(1, hi - lo))
        caps = plancredit.cap(guess, sell_through, ah_each, vendor_sell)
        new = credits(caps)
        for c in cands:
            if c.recipe_id in new:
                c.credit = new[c.recipe_id]
        plan = route(cands, start, target, objective=objective, gather=mining_nodes() if mining else None,
                     ranks=[] if poisons else None)
        made = plancredit.units_made(plan["legs"], {c.recipe_id: c.makes for c in cands})
        final = plancredit.cap(made, sell_through, ah_each, vendor_sell)
        by_recipe = credits(final)
        for c in cands:
            if c.recipe_id in by_recipe:
                c.credit = by_recipe[c.recipe_id]
        plancredit.reprice(plan, {leg["recipe_id"]: by_recipe[leg["recipe_id"]] for leg in plan["legs"]
                                  if leg.get("kind") == "craft" and leg["recipe_id"] in by_recipe})
        return plan, final

    def _leveling_made_values(self, market_id, character_id, profession, cut, sell_side, item_info, cat_items,
                              vendor_sell, mats_side=None):
        """For the Profession Planner: made item -> vendor / AH / disenchant value (each with its basis)
        and the credit for the plan's choice (crafting/madecredit.py). Cached per item."""
        from .crafting.madecredit import METHOD_LABEL, de_value, item_facts, pick
        from .market.disenchant import ClassicDisenchantTable, table_for
        table = table_for(self.repo)
        table_label = ("Classic disenchant table (built in; Forever may differ)" if isinstance(table, ClassicDisenchantTable)
                       else "Everloot's player-reported disenchant results (Classic table where they have none)")
        ench = None
        if character_id:
            pid = self.repo.profession_id("Enchanting")
            row = next((p for p in self.repo.character_professions(character_id) if p["profession_id"] == pid), None)
            ench = row["skill"] if row else None
        # leveling Enchanting now, or the character has it: they may keep the materials
        keep = profession.lower() == "enchanting" or ench is not None
        # GI-049: disenchant credit only when someone on the account can disenchant it (best Enchanting skill)
        here = self.characters_at(market_id)          # ... at this market (GB-176)
        acct_sk = [r["skill"] for r in self.repo.query(
            "SELECT cp.character_id, cp.skill FROM character_profession cp JOIN profession p USING (profession_id) "
            "WHERE p.name='Enchanting'") if int(r["character_id"]) in here and r["skill"] is not None]
        acct_ench = max(acct_sk) if acct_sk else None
        if profession.lower() == "enchanting" and ench is None:
            acct_ench = acct_ench if acct_ench is not None else 0      # leveling it now: from scratch
        best_ench = max(x for x in (ench, acct_ench) if x is not None) if (ench is not None or acct_ench is not None) else None
        price_cache: dict = {}
        def mat_price(i):
            # what a material you get is worth (market/quote.py sell side): market value now (spike-guarded),
            # else the lower of the median and the last price seen (<= 14 days), flagged
            if i not in price_cache:
                price_cache[i] = (mats_side or sell_side).price(i)
            return price_cache[i]

        mat_names: dict = {}

        def mname(i):
            if i not in mat_names:
                info = self.repo.items([i]).get(i)
                mat_names[i] = (info or {}).get("name") or (cat_items.get(i) or {}).get("name") or f"item {i}"
            return mat_names[i]

        cache: dict = {}

        def value(item_id, qty, mode):
            key = (item_id, qty)
            if key not in cache:
                facts = item_facts(item_info.get(item_id), cat_items.get(item_id))
                v = vendor_sell(item_id) or None
                sp = sell_side.price(item_id)
                ah = {"each_gross": sp.value, "each": int(sp.value * (1 - cut)), "value": int(sp.value * (1 - cut)) * qty,
                      "basis": f"{METHOD_LABEL.get(sp.method, sp.method)}, after the {round(cut * 100)}% AH cut",
                      "observed_at": sp.observed_at} if sp else None
                de = de_value(facts, qty, table, mat_price, cut=cut, keep_mats=keep, enchanting_skill=best_ench, names=mname)
                de["credited"] = bool(best_ench is not None and de.get("skill_ok") is not False)
                if not de["credited"] and de.get("value"):
                    de["note"] = ("informational only: " + (de.get("needs") or "no character on the account has Enchanting")
                                  + ", so it isn't credited")
                de["table"] = table_label
                cache[key] = {"item_id": item_id, "name": self._iname(item_id, item_info, cat_items), "qty": qty,
                              "quality": facts.get("quality"), "item_level": facts.get("item_level"),
                              "vendor": {"each": v, "value": v * qty, "basis": "vendor sell price (game data)"} if v else None,
                              "ah": ah, "ah_note": None if ah else "no AH price for it at this house",
                              "de": de}
            d = dict(cache[key])
            d["mode"] = mode
            d["used"], d["credit"] = pick(mode, (d["vendor"] or {}).get("value"), (d["ah"] or {}).get("value"),
                                          d["de"]["value"], de_ok=d["de"].get("credited", False))
            return d

        return value

    def _iname(self, i, item_info, cat_items) -> str:
        return ((item_info.get(i) or {}).get("name") or (cat_items.get(i) or {}).get("name") or f"item {i}")

    # ── farming ─────────────────────────────────────────────────────────────
    @_shared
    def farming(self, market_id: str) -> dict:
        cur = CurrentMarketProvider(self.h, market_id, self.clock(), selling=True)
        sessions = []
        for s in self.repo.query("SELECT session_id FROM farming_session WHERE ended_at IS NOT NULL ORDER BY started_at DESC LIMIT 200"):
            try:
                sessions.append(session_gph(self.repo, s["session_id"], cur, fee_model=FEES,
                                            house_type=self.house_type(market_id)).__dict__)
            except ValueError:
                pass
        # what actually came in (coin + matched AH sales − consumables), next to the estimate (GI-096)
        from .farming.realized import BASIS as REALIZED_BASIS, by_zone, realized_by_session
        real = realized_by_session(self.repo)
        for x in sessions:
            r = real.get(x["session_id"])
            x["realized"] = r
            x["realized_sales"] = r["ah_sales"] if r and r["units_sold"] else None
        rankings = farm_rankings(self.repo, cur, fee_model=FEES, house_type=self.house_type(market_id))
        zones = by_zone(self.repo.query("SELECT session_id, zone FROM farming_session WHERE ended_at IS NOT NULL"), real)
        for lst in rankings.values():
            if isinstance(lst, list):
                for z in lst:
                    z.update(zones.get(z.get("zone"), {"realized_gph": None, "sold_share": None}))
                    z.update(farm_trust(z.get("sessions"), z.get("data_as_of"), self.clock()))
        for x in sessions:
            x.update(farm_trust(1, x.get("data_as_of"), self.clock()))
        return {"rankings": rankings, "sessions": sessions, "realized_basis": REALIZED_BASIS}

    # ── ledger / characters / portfolio ─────────────────────────────────────
    def ledger(self, days: int = 30, character_id: int | None = None) -> dict:
        now = self.clock()
        out = {}
        for label, d in (("day", 1), ("week", 7), ("month", 30), ("range", days)):
            out[label] = ledger.summary(self.repo, since=now - d * DAY_MS, until=now + 1, character_id=character_id)
        out["lifetime"] = ledger.summary(self.repo, since=0, until=now + 1, character_id=character_id)
        out["balances"] = ledger.balances(self.repo)
        out["balance_history"] = ledger.balance_history(self.repo, character_id, since=now - days * DAY_MS)
        out["recent"] = self.repo.query(
            "SELECT t.*, c.name AS character FROM gold_transaction t LEFT JOIN character c USING (character_id) "
            "WHERE (? IS NULL OR t.character_id=?) ORDER BY occurred_at DESC LIMIT 200", (character_id, character_id))
        hours = self.repo.one("SELECT SUM(ended_at-started_at) ms FROM farming_session WHERE ended_at IS NOT NULL")["ms"]
        farm_income = out["lifetime"]["by_group"].get("Farming (in)", 0)
        out["farming_gph_observed_raw"] = round(farm_income / (hours / 3_600_000)) if hours else None
        return out

    def characters(self) -> list[dict]:
        out = []
        bal = {b["character_id"]: b for b in ledger.balances(self.repo)}
        for c in self.repo.characters():
            cid = c["character_id"]
            out.append({**c, "gold": bal.get(cid, {}).get("copper"), "gold_observed_at": bal.get(cid, {}).get("observed_at"),
                        "professions": self.repo.character_professions(cid),
                        "known_recipes": len(self.repo.known_recipe_ids(cid)),
                        "inventory": self.repo.latest_inventory(cid),
                        "sessions": self.repo.one("SELECT COUNT(*) n FROM farming_session WHERE character_id=?", (cid,))["n"],
                        "income_30d": ledger.summary(self.repo, since=self.clock() - 30 * DAY_MS, until=self.clock() + 1,
                                                     character_id=cid)["net"]})
        return out

    def portfolio(self) -> dict:
        rows = self.repo.query("SELECT * FROM portfolio_position ORDER BY acquired_at DESC")
        now = self.clock()
        out, invested, value, realized_total = [], 0, 0, 0
        cost_live, unpriced = 0, 0             # GB-038: Unrealized compares like with like (live positions only)
        tms: dict = {}
        for r in rows:
            pv = self.h.live_price(r["market_id"], r["item_key"], now)
            cost = r["quantity"] * r["unit_cost"]
            cur = pv.value * r["quantity"] if (r["status"] == "open" and pv.is_live) else None
            # closed rows (POST /api/portfolio/{id}/close): unit_sale = what came in per unit, after the AH cut
            realized = (((r["unit_sale"] or 0) if r["status"] == "sold" else 0) * r["quantity"] - cost) \
                if r["status"] in ("sold", "written_off") and (r["status"] == "written_off" or r["unit_sale"] is not None) else None
            if realized is not None:
                realized_total += realized
            if r["status"] == "open":
                invested += cost
                value += cur or 0
                if cur is not None:
                    cost_live += cost
                else:
                    unpriced += 1
            row = {**r, "cost": cost, "current_value": cur, "unrealized": (cur - cost) if cur is not None else None,
                   "realized": realized, "price_live": pv.is_live, "price_observed_at": pv.observed_at}
            if r["status"] == "open" and r["market_id"]:
                # trust of the "value now" (P3-03): what selling it would fetch, by the shared trust model
                tm = tms.setdefault(r["market_id"], TrustModel(self.repo, self.h, r["market_id"], now))
                row.update(tm.sell_price(r["item_key"]).fields())
            out.append(row)
        names = self.names({r["item_key"] for r in rows})
        for r in out:
            r["name"] = names.get(r["item_key"])
        return {"positions": out, "open_cost": invested, "open_value_live": value, "realized_total": realized_total,
                "open_cost_live": cost_live, "unrealized_live": value - cost_live, "open_unpriced": unpriced,
                "note": "Open value uses live prices only; stale positions show no value (not zero)."}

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
        lines, trust = [], []                     # trust[i]: the trust fields of lines[i] (P3-03), or None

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
            lines.append(f"{len(buys)} BUY signal(s): " + ", ".join(x.get("name") or x["item_key"] for x in buys[:5])
                         + words(t) + ".")
            trust.append(t)
        if facts["best_flip"]:
            b = facts["best_flip"]
            lines.append(f"Best flip: {b['name']} (expected +{format_copper(b['expected_net_profit'])}, ROI {b['roi']:.0%}"
                         + (f", confidence {b['conf']:.2f}" if b.get("conf") is not None else "")
                         + (f", data {b['age'] / 3600:.1f} h old" if b.get("age") is not None else "") + "; an estimate).")
            trust.append({"conf": b.get("conf"), "age": b.get("age"), "basis": b.get("basis"),
                          "flags": list(b.get("flags") or []) + ["estimate"]})
        if drops:
            t = tr(drops)
            lines.append("Cheaper than usual: " + ", ".join(
                f"{d['name']} {format_copper(d['price'])} ({d['vs_30d_avg']:+.0%} vs 30-day avg)" for d in facts["drops"])
                + words(t) + ".")
            trust.append(t)
        if rises:
            t = tr(rises)
            lines.append("Pricier than usual (sell?): " + ", ".join(
                f"{d['name']} {format_copper(d['price'])} ({d['vs_30d_avg']:+.0%})" for d in facts["rises"]) + words(t) + ".")
            trust.append(t)
        if facts["ah_to_vendor"]:
            t = tr(vf["ah_to_vendor"][:3])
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
        return {"lines": lines, "line_trust": trust, "facts": facts, "generated_at": now, "method": "rules"}

    def my_items(self, market_id: str | None) -> dict:
        """Everything you hold (bags, bank, your auctions, all characters) valued at today's prices."""
        rows = self.repo.query(
            """SELECT c.name character, s.character_id, s.location, s.item_id, s.quantity, s.observed_at, i.name, i.quality, i.vendor_sell
               FROM inventory_snapshot s JOIN character c USING (character_id) LEFT JOIN item i USING (item_id)
               JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                     GROUP BY character_id, location) m
                 ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at""")
        if market_id:              # valued at this house: only what characters who can sell here hold (GB-176)
            here = self.characters_at(market_id)
            rows = [r for r in rows if int(r["character_id"]) in here]
        by_item: dict[int, dict] = {}
        for r in rows:
            e = by_item.setdefault(r["item_id"], {"item_id": r["item_id"], "name": r["name"], "quality": r["quality"],
                                                  "vendor_sell": r["vendor_sell"], "total": 0, "where": {}})
            e["total"] += r["quantity"]
            k = f"{r['character']} · {r['location']}"
            e["where"][k] = e["where"].get(k, 0) + r["quantity"]
        total, total_7d, now = 0, 0, self.clock()
        today = epoch_day(now)
        cut = cut_rate(self.house_type(market_id) if market_id else None)
        best_total = 0
        # the same table as the item page and the Disenchant finder: Everloot's bands with the built-in Classic
        # table as fallback (GB-178; DisenchantTable alone gave no verdict without Everloot bands)
        from .market.disenchant import table_for
        de_table = table_for(self.repo) if market_id else None
        enchanter = bool(de_table) and self.has_enchanter(market_id)
        mat_prices: dict[int, int | None] = {}
        tm = TrustModel(self.repo, self.h, market_id, now) if market_id else None
        for e in by_item.values():
            a = analyse_item(self.repo, self.h, market_id, str(e["item_id"]), now) if market_id else None
            unit = (a.market_value if a and a.live and a.market_value else (a.hist_median_30d if a else None))
            e["unit_value"], e["basis"] = (unit, "AH") if unit else (e["vendor_sell"], "vendor") if e["vendor_sell"] else (None, None)
            # Auction it or vendor it: net after the AH cut (deposit excluded) vs what a vendor pays.
            vend = e["vendor_sell"] or 0
            net = round(unit * (1 - cut)) if unit else None
            dpd = (a.demand or {}).get("units_per_day") if a else None
            de = self.disenchant_value(market_id, e["item_id"], de_table, mat_prices) if de_table else None
            de_net = de["net"] if de else None
            e["disenchant_net"] = de_net
            if net is None:
                e["verdict"] = "vendor" if vend else None
            else:
                e["verdict"] = "vendor" if vend and net <= vend else "auction"
            if enchanter and de_net and de_net > max(net or 0, vend):
                e["verdict"] = "disenchant"
            e["net_each"], e["over_vendor"] = net, (net - vend) if net is not None and vend else None
            e["demand_per_day"] = dpd
            from .market.demand import share as _share
            e["days_to_sell"] = round(e["total"] / (dpd * _share(a.demand if a else None)), 1) if e["verdict"] == "auction" and dpd else None
            best_total += max(net or 0, vend, (de_net or 0) if enchanter else 0) * e["total"]
            e["value"] = (e["unit_value"] or 0) * e["total"]
            e["trend_7d"] = a.trends.get("7d") if a else None
            e["signal"] = signal_for(a, held_units=e["total"]).signal if a and unit else None
            if a is not None and unit:              # trust of the AH value (P3-03); the row keeps its own `basis`
                tm._a.setdefault(str(e["item_id"]), a)
                q = tm.sell_price(str(e["item_id"]))
                e.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, trust_basis=q.basis, trust_flags=list(q.flags))
            elif e["basis"] == "vendor":
                e.update(conf=0.95, age=None, trust_basis="vendor", trust_flags=[])
            total += e["value"]
            if e["basis"] == "AH" and market_id:
                old = self.repo.one("SELECT market_value FROM price_daily WHERE market_id=? AND item_key=? AND day<=? "
                                    "ORDER BY day DESC LIMIT 1", (market_id, str(e["item_id"]), today - 7))
                total_7d += (old["market_value"] if old and old["market_value"] else e["unit_value"]) * e["total"]
            else:
                total_7d += e["value"]
        items = sorted(by_item.values(), key=lambda e: -e["value"])
        return {"items": items, "total_value": total, "best_total": best_total, "cut_rate": cut,
                "to_auction": sum(1 for e in items if e["verdict"] == "auction"),
                "to_vendor": sum(1 for e in items if e["verdict"] == "vendor"),
                "to_disenchant": sum(1 for e in items if e["verdict"] == "disenchant"), "enchanter": enchanter,
                "change_7d": round(total / total_7d - 1, 4) if total_7d else None,
                "locations": sorted({r["location"] for r in rows})}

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
        from .flipping import scorecard as _sc
        return _sc.evaluate(self, market_id, horizon_days)

    def capital_rank(self, market_id: str, source: str = "flips", *, strategy: str = "balanced",
                     bankroll: int | None = None, max_item_pct: float | None = None,
                     max_group_pct: float | None = None, include_demoted: bool = False,
                     include_check: bool = False) -> dict:
        """Profit per gold per day, quarter-Kelly sizes and test buys (flipping/capital.py) for the
        Flipping page (source=flips) or Neutral/Faction flips (source=cross)."""
        from .flipping import capital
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

    def overview(self, market_id: str | None) -> dict:
        led = self.ledger(30)
        res: dict = {"market_id": market_id, "total_gold": sum((b["copper"] or 0) for b in led["balances"]),
                     "gold_observed_at": max((b["observed_at"] or 0 for b in led["balances"]), default=None),
                     "daily_net": led["day"]["net"], "weekly_net": led["week"]["net"], "monthly_net": led["month"]["net"],
                     "best_farm": None, "best_craft": None, "best_flip": None, "alerts": [], "movers": [],
                     "profession_performance": []}
        if not market_id:
            return res
        res["alerts"] = check_alerts(self.repo, self.h, self.clock())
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
        from .events import next_occurrence
        today = epoch_day(self.clock())
        out = []
        for e in self.repo.query("SELECT * FROM content_event"):
            nxt = next_occurrence(dict(e), today)
            if nxt is not None:
                out.append({"event_id": e["event_id"], "name": e["name"], "day": nxt, "days_until": nxt - today,
                            "recurring": bool(e["recurs"])})
        return sorted(out, key=lambda x: x["day"])[:n]

    # ── demand calibration (market/calibration.py) and own-house sync (sources/own_sync.py) ────────
    def calibration(self) -> dict:
        from .market.calibration import summary
        return summary(self.repo, self.clock())

    def refresh_calibration(self) -> dict:
        from .market.calibration import refresh
        return refresh(self.repo, self.clock())

    def item_sales(self, market_id: str, item_key: str, days: int = 30) -> dict:
        from .market.calibration import item_sales
        return item_sales(self.repo, market_id, item_key, self.clock(), days)

    def own_sync_status(self) -> dict:
        from .sources.own_sync import decide
        return {**decide(self.repo, self.clock()), "last": self.repo.get_setting("own_sync.last")}

    # ── user data and change counters (SQL moved from the api/server.py handlers, GI-057) ──────────────
    # Reads and writes only: the handler keeps the write lock / retry (App.write_lock, App._user_write) and
    # the commit, exactly as before.
    def markets(self) -> list[dict]:
        return self.repo.query("SELECT * FROM market ORDER BY market_id")

    def content_events(self) -> list[dict]:
        return self.repo.query("SELECT * FROM content_event ORDER BY day")

    def price_alerts(self) -> list[dict]:
        return self.repo.query("SELECT * FROM price_alert ORDER BY created_at DESC")

    def newest_snapshot_at(self, market_id: str) -> int | None:
        """The newest complete non-auctionhouse.fyi snapshot of a house (hour-of-day trust)."""
        last = self.repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 "
                             "AND source!='ahfyi'", (market_id,))
        return last["t"] if last else None

    def page_fingerprint(self) -> dict | None:
        """What the API's page cache keys on: new batches, rollups, gold, farming, recipes, trainers."""
        return self.repo.one("""SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                                 (SELECT value FROM user_setting WHERE key='rollup_version') p,
                                 (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                                 (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                                 (SELECT COUNT(*) FROM recipe) r,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                                 (SELECT value FROM user_setting WHERE key='hub.recipes_sha') k,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM trainer_service) tr""")

    def version_counters(self) -> dict | None:
        """The cheap counters /api/version derives the dashboard's `game` and `market` fingerprints from."""
        return self.repo.one(
            """SELECT (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                      (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                      (SELECT COUNT(*) FROM character) c,
                      (SELECT COUNT(*) FROM recipe) r,
                      (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source='addon') a,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                      (SELECT value FROM user_setting WHERE key='rollup_version') p""")

    def crafts_made_since(self, since: int) -> dict[int, int]:
        """recipe_id -> crafts logged by the addon since `since` (the saved crafting plan's progress)."""
        return {r["recipe_id"]: r["n"] for r in self.repo.query(
            "SELECT recipe_id, SUM(crafts) n FROM craft_log WHERE occurred_at>=? GROUP BY recipe_id", (since,))}

    def recipe_names(self) -> list[dict]:
        return [{"recipe_id": r["recipe_id"], "name": r["name"], "profession": r["profession"]} for r in self.repo.query(
            """SELECT r.recipe_id, r.name, p.name profession FROM recipe r LEFT JOIN profession p USING (profession_id)
               ORDER BY r.name""")]

    def add_tracker_removal(self, tracker: str, item_id: int, quantity: int, reason: str, value, note,
                            created_at: int) -> int:
        return self.repo.conn.execute(
            "INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, note, created_at) VALUES (?,?,?,?,?,?,?)",
            (tracker, item_id, quantity, reason, value, note, created_at)).lastrowid

    def undo_tracker_removal(self, removal_id: int) -> int:
        """Rows deleted (0: no such removal)."""
        return self.repo.conn.execute("DELETE FROM tracker_removal WHERE removal_id=?", (removal_id,)).rowcount

    def set_recipe_bands(self, recipe_id: int, vals: list) -> None:
        """Your skill colours for a recipe: the override setting and the recipe row, in the caller's ONE
        transaction (GB-098)."""
        ov = self.repo.get_setting("recipe_band_overrides") or {}
        ov[str(recipe_id)] = vals
        self.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                               "SET value=excluded.value", ("recipe_band_overrides", json.dumps(ov)))
        self.repo.conn.execute("UPDATE recipe SET skill_orange=?, skill_yellow=?, skill_green=?, skill_grey=? "
                               "WHERE recipe_id=?", (*vals, recipe_id))

    def character_exists(self, character_id: int) -> bool:
        return self.repo.one("SELECT 1 FROM character WHERE character_id=?", (character_id,)) is not None

    def add_position(self, vals: tuple) -> None:
        """vals: (character_id, market_id, item_key, quantity, unit_cost, acquired_at, source)."""
        self.repo.conn.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, "
                               "acquired_at, source) VALUES (?,?,?,?,?,?,?)", vals)

    def position(self, position_id: int) -> dict | None:
        return self.repo.one("SELECT * FROM portfolio_position WHERE position_id=?", (position_id,))

    def close_position(self, pos: dict, qty: int, status: str, closed_at: int, unit_sale: int) -> int:
        """Close `qty` units of an open position: all of them on its row, or split off onto a new closed
        row. -> the id of the closed row."""
        c = self.repo.conn
        if qty == pos["quantity"]:
            c.execute("UPDATE portfolio_position SET status=?, closed_at=?, unit_sale=? WHERE position_id=? AND status='open'",
                      (status, closed_at, unit_sale, pos["position_id"]))
            return pos["position_id"]
        c.execute("UPDATE portfolio_position SET quantity=quantity-? WHERE position_id=? AND status='open' AND quantity>?",
                  (qty, pos["position_id"], qty))
        cur = c.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, acquired_at, "
                        "status, closed_at, unit_sale, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (pos["character_id"], pos["market_id"], pos["item_key"], qty, pos["unit_cost"], pos["acquired_at"],
                         status, closed_at, unit_sale, pos["source"]))
        return cur.lastrowid

    def delete_position(self, position_id: int):
        return self.repo.conn.execute("DELETE FROM portfolio_position WHERE position_id=?", (position_id,))

    def watchlist_rows(self) -> list[dict]:
        return self.repo.query("SELECT * FROM watchlist ORDER BY created_at DESC")

    def add_watch(self, market_id: str, item_key: str, created_at: int) -> None:
        self.repo.conn.execute("INSERT OR REPLACE INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)",
                               (market_id, item_key, created_at))

    def delete_watch(self, market_id: str, item_key: str) -> int:
        return self.repo.conn.execute("DELETE FROM watchlist WHERE market_id=? AND item_key=?",
                                      (market_id, item_key)).rowcount

    def add_price_alert(self, market_id: str, item_key: str, direction: str, threshold: int, created_at: int) -> None:
        self.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                               "VALUES (?,?,?,?,?)", (market_id, item_key, direction, threshold, created_at))

    def delete_price_alert(self, alert_id: int) -> None:
        self.repo.conn.execute("DELETE FROM price_alert WHERE alert_id=?", (alert_id,))

    def deal_alerts(self, limit: int) -> dict:
        """The newest `limit` deals and how many are unseen in all (not just in the window, GB-116)."""
        rows = self.repo.query(f"SELECT * FROM deal_alert ORDER BY created_at DESC LIMIT {int(limit)}")
        n = cast(dict, self.repo.one("SELECT COUNT(*) n FROM deal_alert WHERE seen_at IS NULL"))["n"]   # COUNT: always a row
        return {"deals": rows, "unseen": n}

    def mark_deals_seen(self, keys: list[str] | None, clock, shown: int) -> None:
        """Mark seen (at clock()) the deals with these keys (at most 1000), or without keys the newest `shown`."""
        if keys is None:
            self.repo.conn.execute(
                "UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                f"(SELECT alert_key FROM deal_alert ORDER BY created_at DESC LIMIT {int(shown)})", (clock(),))
            return
        for i in range(0, min(len(keys), 1000), 400):
            part = keys[i:i + 400]
            self.repo.conn.execute(f"UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                                   f"({','.join('?' * len(part))})", (clock(), *part))

    def add_test_deal(self, now: int):
        return self.repo.conn.execute(
            "INSERT OR REPLACE INTO deal_alert (alert_key, kind, title, detail, created_at) "
            "VALUES ('test','test','Test alert','Notifications from Gold Intel are working.',?)", (now,))

    def follow_guide_source(self, source_key: str, follow: bool) -> None:
        self.repo.conn.execute("UPDATE guide_source SET follow=? WHERE source_key=?", (1 if follow else 0, source_key))

    def add_content_event(self, name: str, day: int, categories: str, note: str | None, created_at: int,
                          recurs: str | None) -> None:
        self.repo.conn.execute("INSERT INTO content_event (name, day, categories, note, source, created_at, recurs) "
                               "VALUES (?,?,?,?,?,?,?)", (name, day, categories, note, "you", created_at, recurs))

    def delete_content_event(self, event_id: int) -> None:
        """Your own events only: the built-in ones (with a key) stay."""
        self.repo.conn.execute("DELETE FROM content_event WHERE event_id=? AND key IS NULL", (event_id,))


def _copy_trust(rows: list[dict], by_key: dict, key) -> None:
    """Copies the trust fields (P3-03) of the opportunity each derived row (capital plan, capital rank)
    came from; the row's own `flags` are kept, the trust flags go to `trust_flags`."""
    for r in rows:
        o = by_key.get(key(r))
        if not o:
            continue
        r.update({k: o.get(k) for k in ("quote", "conf", "age", "basis") if k in o})
        r["trust_flags"] = list(o.get("flags") or [])


def _trust_rows(model, rows: list[dict], *, buy: str | None = None, sell: str | None = None,
                keep_basis: bool = False) -> None:
    """Adds the shared trust fields (market/quote.py) to recommendation rows: quote/conf/age/basis/flags of
    the row's buy leg (`buy` = its item-id key) and/or sell leg (`sell`), the weakest of them. A row that
    already has a human-readable `basis` keeps it (`keep_basis`) and gets the trust basis as `quote_basis`."""
    for r in rows:
        legs = []
        if buy and r.get(buy) is not None:
            legs.append(model.buy_price(r[buy]))
        if sell and r.get(sell) is not None:
            legs.append(model.sell_price(r[sell]))
        t = combine_quotes(legs)
        t.pop("observed_at", None)
        if keep_basis and "basis" in r:
            t["quote_basis"] = t.pop("basis")
        r.update(t)


def _deposit_risk(repo, now: int):
    from .market.expiry import DepositRisk
    return DepositRisk(repo, now, FEES)


def _competitor_listings(repo, market_id: str, item_key: str, at: int, own: list) -> list[tuple[int, int]]:
    """[(unit, qty)] of the snapshot at `at` without your own active auctions (GB-066): a Blizzard listing is
    yours when its id is one of your auction ids (bz:<id>); an addon scan has no ids, so your auctions' units
    are taken off the listings at the same unit price."""
    mine_ids = {f"bz:{aid}" for aid, _, _ in own if aid}
    rows = repo.query("SELECT auction_ref, unit_buyout, quantity FROM auction_observation WHERE market_id=? "
                      "AND item_key=? AND observed_at=? AND unit_buyout>0", (market_id, item_key, at))
    matched = {r["auction_ref"] for r in rows if r["auction_ref"] in mine_ids}
    left: dict[int, int] = {}
    for aid, unit, qty in own:
        if unit and f"bz:{aid}" not in matched:
            left[round(unit)] = left.get(round(unit), 0) + qty
    out = []
    for r in sorted(rows, key=lambda x: x["unit_buyout"]):
        if r["auction_ref"] in matched:
            continue
        q, u = int(r["quantity"]), int(r["unit_buyout"])
        take = min(q, left.get(u, 0))
        if take:
            left[u] -= take
            q -= take
        if q > 0:
            out.append((u, q))
    return out


DEPOSIT_NOTE = ("expected deposit loss included where the deposit is known here (deposit x expected expiries; a sale "
                "refunds it); rows marked 'deposits not included' have no learned or mail deposit")


def _ah_deposit(risk, market_id: str, item_key: str, units: float, demand: dict | None) -> dict:
    """The AH leg's expected deposit loss for listing `units` (GB-174, decision 6): DepositRisk.assess (deposit x
    expected expiries before a sale; a refunded deposit is not a cost). {"deposit_cost": copper or None when not
    known, "deposit_basis"}: a page that can't model it says "deposits not included"."""
    iid = split_item_key(str(item_key))[0]
    est = risk.assess(market_id, iid, units, demand)
    if est.get("known"):
        return {"deposit_cost": int(est["cost"]), "deposit_basis": est.get("basis")}
    return {"deposit_cost": None, "deposit_basis": "deposits not included: " + str(est.get("basis") or "not known here")}


def _potential(a) -> str | None:
    if not a.live or not a.hist_median_30d or not a.market_value:
        return None
    r = a.market_value / a.hist_median_30d
    return "buy-side" if r < 0.85 else "sell-side" if r > 1.15 else "neutral"

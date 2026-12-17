"""Pre-built heavy results, kept in the database so a cold page opens at once (perf pass 2, 2026-12-11).

Flipping (`Services.flips`), the movers list (`search_items`), Crafting and Neutral ⇄ Faction take seconds to build
on a real house (Flipping ~7 s on a 900 MB database: one analysis per item of the house). The background
pre-build (workers/prebuild.py, run by the cache warmer once new data has settled) builds them once per new data
and keeps the result here. The services memo (services/__init__._shared) reads a kept result on a miss, so the
first visit after a scan, after a restart or after the memo's 15 minutes is a read, not a build.

A kept result is served only while ALL of these hold (otherwise the call is built as before, never a guess):
  * `data_key` (opportunities.data_key: newest batch, rollup version) is the current one;
  * `stamp` (input_stamp below: your settings and the tables your own data lives in) is unchanged;
  * it is under MAX_AGE_MS old and no live-window / 12 h limit of the house's newest scan was crossed since it was
    built (the same rule as the stored Opportunities board: opportunities.stored_current), so its confidences are
    the pages' confidences within the hour;
  * it survives a JSON round trip unchanged (checked when it is kept): what is served equals what was built.
When served, every `age` / `age_s` is moved on by the time since the build and `stale` re-evaluated
(api/ages.shift_ages, as the response cache does), so a kept result never shows old data as fresh.

Storage: rows of `opportunity_snapshot` whose key starts with PREFIX (no new table, no migration): one row per
function and arguments, replaced on every build, so the store is bounded by the fixed list the pre-build makes
(workers/prebuild.SPECS x the houses it builds).
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import Any

log = logging.getLogger(__name__)

PREFIX = "prebuilt|"
NAMES = frozenset({"flips", "search_items", "crafting", "cross_ah", "farming"})   # Services methods whose results are kept
ENABLED = [True]                    # read kept results (only where the services memo is on: the running app)
MAX_AGE_MS = 3_600_000              # = opportunities.STORE_MAX_AGE_MS
SERVED = {"hits": 0, "misses": 0, "stale": 0}   # this process: kept results served / not current / stood in
LOCAL = threading.local()           # LOCAL.off: this thread builds from the data (the pre-build itself)
#                                     LOCAL.stand_ins: this thread may be served stale stand-ins (stand_ins())


class stand_ins:
    """`with stand_ins():` a page request that only DISPLAYS kept calls (Overview, Flipping, Crafting, Cross-AH) may be
    served a result only newer data has overtaken, marked kept_stale, while the background rebuilds it. Never set
    around anything that stores what it builds (a board, the pre-build): a stored build must rest on current data."""

    def __enter__(self):
        self._prev = getattr(LOCAL, "stand_ins", False)
        LOCAL.stand_ins = True
        return self

    def __exit__(self, *exc) -> None:
        LOCAL.stand_ins = self._prev

# user_setting keys that are status, logs or UI state, never an input of a computed result: a change to them does not
# make a kept result stale. Anything else (your strategy, fees, preferences, ...) is part of the stamp, so a key
# missing here only costs a rebuild, never a wrong answer.
_VOLATILE = ("addon_data", "autowatch", "last_", "db.", "sv_", "own_sync.", "hub.", "app_update", "alerts.",
             "guides.", "backup.", "ingest_log.", "advisor.", "cart", "craft_plan", "route.", "remote", "rollup_pending",
             "raw.changed_at", "own_auction.seen", "inventory.seen", "inventory.read", "attribution.", "prebuild.",
             "visits.", "xsales.")   # xsales.: third-party sales download status (sources/external_sales.py); visits.dashboard: when you looked (services/missed.record_visit), not an input
# The tables your own data (addon imports, the dashboard, the shared feeds) lives in: their row count and highest
# rowid are part of the stamp. Price data (observations, daily prices, demand) is covered by data_key.
_COUNTED = ("character", "character_profession", "character_recipe", "recipe", "recipe_reagent", "recipe_output",
            "vendor_price", "auction_deposit", "own_auction", "inventory_snapshot", "trade_prediction", "craft_log",
            "de_event", "de_mat", "watchlist", "disenchant_band", "disenchant_material", "gold_snapshot",
            "gold_transaction", "farming_session", "price_alert", "market", "market_alias", "trainer_service",
            "action_time", "signal_tag", "demand_calibration", "recipe_catalog", "profession", "content_event",
            "loot_table_entry", "auction_mail", "community_scan")
_ROWID_ONLY = ("item", "catalog_item", "community_sales", "deal_alert", "external_daily", "external_sales")   # big: newest rowid only
_STAMP_SQL: dict[str, str] = {}      # per database file: the statement (tables that exist there)


def _stamp_sql(repo) -> str:
    cid = str(getattr(repo, "cache_id", id(repo)))
    sql = _STAMP_SQL.get(cid)
    if sql is None:
        have = {r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='table'")}
        parts = [f"(SELECT COUNT(*) || ':' || IFNULL(MAX(rowid), 0) FROM {t}) AS {t}" for t in _COUNTED if t in have]
        parts += [f"(SELECT IFNULL(MAX(rowid), 0) FROM {t}) AS {t}" for t in _ROWID_ONLY if t in have]
        sql = "SELECT " + ", ".join(parts or ["0 AS none"])
        if len(_STAMP_SQL) > 32:
            _STAMP_SQL.clear()
        _STAMP_SQL[cid] = sql
    return sql


def input_stamp(repo) -> str | None:
    """A short digest of everything a kept result depends on besides the price data: your settings (minus the
    _VOLATILE status keys) and the count / newest row of each table your own data lives in. None when it cannot be
    read (a kept result is then never served)."""
    try:
        h = hashlib.sha1()
        for r in repo.query("SELECT key, value FROM user_setting ORDER BY key"):
            if not str(r["key"]).startswith(_VOLATILE):
                h.update(f"{r['key']}={r['value']}\x00".encode())
        row = repo.one(_stamp_sql(repo))
        h.update(json.dumps(dict(row) if row else {}, sort_keys=True, default=str).encode())
        from ..sources.external_read import suppressed
        if suppressed():          # inside own_only() (the in-game file): never matches a result built with figures on
            h.update(b"\x00external:own_only")
        return h.hexdigest()[:20]
    except Exception:  # noqa: BLE001 - unknown: nothing kept is served
        return None


def settings_stamp(repo) -> str | None:
    """A digest of your settings alone (minus the _VOLATILE status keys): what may NOT differ for a kept result to be
    served while it is being refreshed (serve_stale). New data may; a changed setting never."""
    try:
        h = hashlib.sha1()
        for r in repo.query("SELECT key, value FROM user_setting ORDER BY key"):
            # rollup_version is data (part of data_key), not one of your settings
            if not str(r["key"]).startswith(_VOLATILE) and r["key"] != "rollup_version":
                h.update(f"{r['key']}={r['value']}\x00".encode())
        from ..sources.external_read import suppressed
        if suppressed():
            h.update(b"\x00external:own_only")
        return h.hexdigest()[:20]
    except Exception:  # noqa: BLE001 - unknown: nothing stale is served
        return None


def row_key(name: str, args: dict) -> str | None:
    """The store key of one call: PREFIX + name + its bound arguments as JSON; None when an argument is not plain."""
    try:
        return PREFIX + name + "|" + json.dumps(args, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None


def _same(a: Any, b: Any) -> bool:
    """a (read back from JSON) equals b (built), a tuple of b being read back as a list (Flipping's price `tiers`:
    every reader unpacks the pairs, and the API sends both as JSON arrays)."""
    if isinstance(b, tuple):
        b = list(b)
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return bool(a == b)


def exact_json(result: Any) -> str | None:
    """The result as JSON when it reads back the same (_same: no set, non-string key, NaN or other type that JSON
    would change; tuples read back as lists), else None: only such a result is kept, so a served result is the built
    one, and the API's answer from it is byte for byte the answer from a build."""
    try:
        s = json.dumps(result, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        return None
    try:
        return s if _same(json.loads(s), result) else None
    except (ValueError, RecursionError):
        return None


def window_ok(built: int, now: int, scan: tuple | None) -> bool:
    """Under MAX_AGE_MS old and no live-window or 12 h limit of the house's newest scan (observed_at, source) crossed
    since the build (opportunities.stored_current's rule)."""
    if not 0 <= now - built < MAX_AGE_MS:
        return False
    if scan and scan[0]:
        from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
        a0, a1 = built - scan[0], now - scan[0]
        for limit in {STALE_AFTER_MS.get(scan[1] or "", NEWEST_SCAN_MAX_MS), NEWEST_SCAN_MAX_MS}:
            if a0 <= limit < a1:
                return False
    return True


def save(repo, name: str, args: dict, result: Any, *, data_key: Any, stamp: str | None, built_at: int,
         build_id: str | None = None) -> bool:
    """Keep one result (replacing the previous one for the same call). False (nothing kept) when the call or the
    result is not plain JSON, or the stamp is unknown. The caller holds a background write turn (writer.background)."""
    key, body = row_key(name, args), exact_json(result)
    if key is None or body is None or stamp is None:
        log.info("prebuilt: %s not kept (%s)", name, "arguments" if key is None else "result" if body is None else "stamp")
        return False
    meta = json.dumps({"data_key": data_key, "stamp": stamp, "build_id": build_id, "market_id": args.get("market_id"),
                       "sstamp": settings_stamp(repo)})
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("INSERT OR REPLACE INTO opportunity_snapshot (market_id, built_at, data_key, body) VALUES (?,?,?,?)",
                  (key, int(built_at), meta, body))
        c.commit()
    except Exception:
        c.rollback()
        raise
    return True


def meta(repo, name: str, args: dict) -> dict | None:
    """The kept call's built_at / data_key / stamp / build_id, without reading its body."""
    key = row_key(name, args)
    if key is None:
        return None
    try:
        r = repo.one("SELECT built_at, data_key FROM opportunity_snapshot WHERE market_id=?", (key,))
    except Exception:  # noqa: BLE001 - before migration 14
        return None
    if not r:
        return None
    try:
        m = json.loads(r["data_key"] or "{}")
    except ValueError:
        return None
    return {**m, "built_at": int(r["built_at"])} if isinstance(m, dict) else None


def current(m: dict | None, *, data_key: Any, stamp: str | None, now: int, scan: tuple | None) -> bool:
    """Whether a kept call (its meta) may be served now."""
    if not m or stamp is None or m.get("stamp") != stamp:
        return False
    if json.loads(json.dumps(m.get("data_key"))) != json.loads(json.dumps(data_key)):
        return False
    return window_ok(int(m["built_at"]), now, scan)


def data_key(repo) -> list:
    """What a board or a kept result was built from: the newest batch and the rollup version (the cache warmer's
    key; opportunities.data_key)."""
    r = repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                 "(SELECT value FROM user_setting WHERE key='rollup_version') v")
    return [r["b"], r["v"]] if r else [0, None]


def newest_scans(repo, houses) -> dict:
    """house -> (newest observed_at ms, its source) of the house's own scans (shared AH.fyi rows excluded, as
    data_key), or (None, None) when it has none or the table cannot be read (opportunities._newest_scans)."""
    out: dict = {}
    for h in houses:
        try:
            r = repo.one("SELECT observed_at t, source s FROM ingest_batch WHERE market_id=? AND source!='ahfyi' "
                         "ORDER BY observed_at DESC LIMIT 1", (h,))
        except Exception:  # noqa: BLE001 - no table: the age is unknown, said so
            r = None
        out[h] = (int(r["t"]), r["s"]) if r and r["t"] else (None, None)
    return out


STALE_SERVE_MS = 3 * 3_600_000      # a kept result may stand in while it is rebuilt, up to this old (serve_stale)
CATCH_UP_SERVE_MS = 36 * 3_600_000  # ...and during a catch-up (writer.catching_up), up to this old


def stale_ok(repo, m: dict, *, now: int, scan: tuple | None) -> bool:
    """Whether a kept call that is no longer current may still stand in while the background rebuilds it: your
    settings are the same (only data moved on), it is under STALE_SERVE_MS old, and the house's newest scan has
    not crossed its live window or the 12 h limit since it was built (so stale data is never shown as live; ages
    are shifted and the result says `kept_stale`)."""
    if not m or not m.get("sstamp") or m.get("sstamp") != settings_stamp(repo):
        return False
    built = int(m["built_at"])
    from ..writer import catching_up
    if catching_up():
        # during a catch-up a rebuild can take hours: the last build stands in up to CATCH_UP_SERVE_MS old,
        # whatever windows it crossed; the page says "as of" its build (overview_stale) and ages are shifted
        return 0 <= now - built < CATCH_UP_SERVE_MS
    if not 0 <= now - built < STALE_SERVE_MS:
        return False
    # the house's prices must not have stopped being live (or crossed 12 h) since the build: its confidence and
    # stale flags were computed then (window_ok's scan rule without its one-hour limit)
    return _no_crossing(built, now, scan)


def _no_crossing(built: int, now: int, scan: tuple | None) -> bool:
    if not (scan and scan[0]):
        return True
    from ..market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
    a0, a1 = built - scan[0], now - scan[0]
    return not any(a0 <= limit < a1 for limit in {STALE_AFTER_MS.get(scan[1] or "", NEWEST_SCAN_MAX_MS),
                                                    NEWEST_SCAN_MAX_MS})


def load(repo, name: str, args: dict, now: int, *, allow_stale: bool = False, with_flag: bool = False) -> Any:
    """The kept result of this call, aged to `now`, when it is current; else None (build it). With allow_stale, a
    result that only newer data has overtaken (stale_ok) is returned too, marked `kept_stale` (0.26.0: on a busy
    database the foreground rebuild timed the Trading Desk out). with_flag: return (result, stale) instead."""
    _newest_scans, _data_key = newest_scans, data_key
    key = row_key(name, args)
    if key is None:
        return None
    try:
        r = repo.one("SELECT built_at, data_key, body FROM opportunity_snapshot WHERE market_id=?", (key,))
    except Exception:  # noqa: BLE001
        return None
    if not r:
        SERVED["misses"] += 1
        return None
    try:
        m = json.loads(r["data_key"] or "{}")
        m["built_at"] = int(r["built_at"])
        mk = args.get("market_id")
        scan = _newest_scans(repo, [mk])[mk] if mk else None
        stale = False
        if not current(m, data_key=_data_key(repo), stamp=input_stamp(repo), now=now, scan=scan):
            if not (allow_stale and stale_ok(repo, m, now=now, scan=scan)):
                SERVED["misses"] += 1
                return None
            stale = True
        out = json.loads(r["body"])
    except (ValueError, TypeError, KeyError):
        SERVED["misses"] += 1
        return None
    SERVED["stale" if stale else "hits"] += 1
    from ..api.ages import shift_ages
    out = shift_ages(out, max(0, now - m["built_at"]) // 1000)
    if stale:
        LOCAL.stood_in = min(int(m["built_at"]), getattr(LOCAL, "stood_in", None) or int(m["built_at"]))
    if stale and isinstance(out, dict):
        out["kept_stale"] = {"built_at": m["built_at"], "age_s": max(0, now - m["built_at"]) // 1000,
                             "note": "newer data arrived since this was built: it is being rebuilt in the background"}
    return (out, True) if with_flag else out

"""Local HTTP API + static dashboard, standard library only.

Security
- Binds to 127.0.0.1 by default. Binding elsewhere REQUIRES GOLDINTEL_API_TOKEN; requests must
  then send 'Authorization: Bearer <token>'.
- Locally, /api/* needs the per-install secret (local-auth.key beside the database) as a Bearer header,
  or the session cookie a one-time sign-in link sets (api/localauth.py, GB-042). /healthz and the
  static files stay open.
- Request bodies are size-capped; JSON is validated; SQL is parameterised in the services.
- Static files are served only from the web directory (no path traversal).
- Errors are logged without request bodies or headers (no credential leakage).
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import mimetypes
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .. import supervisor
from ..advisor.advisor import PROFILES, Advisor
from ..advisor.providers import provider_from_settings, provider_status
from ..companion.importer import import_export
from ..db.repository import SQLiteRepository, now_ms
from ..flipping.engine import STRATEGIES, CapitalRules
from ..ingest.service import IngestService
from ..ledger import ledger
from ..money import parse_money
from . import httpguard
from .inputs import ApiError, as_bool, as_float, as_int, as_money, as_str, bad, choice, SQLITE_MAX  # noqa: F401 - ApiError re-exported
from ..services import Services
from ..userwrite import WriteBusy, set_settings as set_settings_atomic, user_write
from ..version import addon_version, app_version, server_header
from ..writer import JOBS, WRITER, UserLock

log = logging.getLogger("goldintel.api")
MAX_BODY = 128 * 1024 * 1024
HANDLER_TIMEOUT_S = 30
MAX_CONNECTIONS = 64
WEB_DIR = Path(os.environ.get("GOLDINTEL_WEB_DIR") or Path(__file__).resolve().parents[3] / "web")


def _int(q: dict, k: str, default=None):
    """A query integer: ASCII digits within SQLite's range, else 400 naming `k` (GB-114)."""
    return as_int(q.get(k), k, default=default)


def _id_set(v) -> set[int]:
    """Comma-separated ids; anything else in the list is ignored (int('²') raised, GB-114)."""
    return {int(x) for x in (v or "").split(",") if x.strip().isascii() and x.strip().isdigit() and len(x.strip()) <= 12}


def _money_or_none(v):
    try:
        return parse_money(v) if v else None
    except ValueError:
        raise ApiError(400, "bankroll: enter an amount like 250g") from None


def _float(q: dict, k: str, default=None):
    v = q.get(k)
    if v in (None, ""):
        return default
    f = as_float(v, k)
    if not 0 <= f <= 10:
        raise ApiError(400, f"{k} out of range", k)
    return f


def _item_key(q: dict, field: str = "item") -> str:
    k = str(q.get("item") or "")
    m = re.match(r"^([0-9]{1,19})(?:\|[\w:.;=,-]+)?$", k, re.ASCII)
    if not m or int(m.group(1)) > SQLITE_MAX:
        raise ApiError(400, f"{field} must be an item id", field)
    return k


class App:
    """Routes -> handlers. One SQLite connection per request thread."""

    def __init__(self, db_path: str, clock=now_ms) -> None:
        self.db_path, self.clock = db_path, clock
        self.local = threading.local()
        # POST handlers hold this: it also takes a USER turn in the writer queue (writer.py), so your
        # saves go ahead of background writers, which hand their turn over between slices (GI-017)
        self.write_lock = UserLock("api")
        self._cache: "collections.OrderedDict" = collections.OrderedDict()   # LRU, bounded by bytes (GI-051)
        self._cache_sizes: dict = {}
        self._recent: "collections.OrderedDict" = collections.OrderedDict()
        self._recent_at: dict = {}                       # key -> when the dashboard last asked (GB-049)
        self._inflight: dict = {}
        self._refreshing: set = set()
        self._lock = threading.RLock()                 # re-entrant: _store calls _touch under it (GB-110)
        self.warmer = None
        self.routes: list[tuple[str, re.Pattern, callable]] = []
        r = self.route
        r("GET", r"/api/status", self.status)
        r("GET", r"/api/version", self.version)
        r("GET", r"/api/markets", lambda s, q, b: s.repo.query("SELECT * FROM market ORDER BY market_id"))
        r("GET", r"/api/overview", lambda s, q, b: s.overview(self.market(s, q)))
        r("GET", r"/api/items", lambda s, q, b: s.search_items(self.market(s, q, True), q.get("q", ""), self._limit(q)))
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)", lambda s, q, b, key: s.item_detail(self.market(s, q, True), key, _int(q, "days", 60)))
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/signals", lambda s, q, b, key: s.item_signals(self.market(s, q, True), key))
        r("GET", r"/api/items/(?P<key>[0-9]+(?:\|[\w:.;=,-]+)?)/hours", self.item_hours)
        r("GET", r"/api/hours", self.house_hours)
        r("GET", r"/api/signals/shortage", lambda s, q, b: s.signals_shortage(self.market(s, q, True)))
        r("GET", r"/api/signals/flow", self.signals_flow)
        r("GET", r"/api/signals/dips", lambda s, q, b: s.signals_dips(self.market(s, q, True), q.get("declining") == "1"))
        r("GET", r"/api/flips", self.flips)
        r("GET", r"/api/craft-plan", self.craft_plan)
        r("POST", r"/api/craft-plan", self.craft_plan_save)
        r("POST", r"/api/craft-plan/clear", self.craft_plan_clear)
        r("GET", r"/api/craft-tracker", lambda s, q, b: __import__("goldintel.crafting.tracker", fromlist=["track"]).track(s, _int(q, "days", 60)))
        r("GET", r"/api/flip-tracker", lambda s, q, b: __import__("goldintel.flipping.tracker", fromlist=["track"]).track(s, _int(q, "days", 60)))
        r("GET", r"/api/item-names", lambda s, q, b: s.item_names(q.get("q", ""), q.get("market") or None))
        r("GET", r"/api/sniper-settings", lambda s, q, b: __import__("goldintel.posting", fromlist=["x"]).sniper_load(s.repo))
        r("POST", r"/api/sniper-settings", self.set_sniper)
        r("GET", r"/api/posting-rules", self.get_post_rules)
        r("POST", r"/api/posting-rules", self.set_post_rules)
        r("GET", r"/api/events", lambda s, q, b: s.repo.query("SELECT * FROM content_event ORDER BY day"))
        r("POST", r"/api/events", self.add_event)
        r("POST", r"/api/events/(?P<eid>\d+)/delete", self.del_event)
        r("GET", r"/api/events/(?P<eid>\d+)/plan", self.event_plan)
        r("GET", r"/api/swing", lambda s, q, b: s.swing(self.market(s, q, True), _int(q, "horizon", 3)))
        r("GET", r"/api/cross-ah", lambda s, q, b: s.cross_ah(self.market(s, q, True), _float(q, "min_roi"),
                                                            capital=_int(q, "capital"), max_share=_float(q, "max_share"),
                                                            plan_filter={"dir": q.get("dir"), "min_profit": _int(q, "min_profit"),
                                                                         "demand": q.get("demand"), "quest": q.get("quest"),
                                                                         "from_cart": q.get("plan_from") == "cart"}))
        r("POST", r"/api/capital-plan", self.capital_plan)
        r("POST", r"/api/tracker/remove", self.tracker_remove)
        r("POST", r"/api/tracker/remove/(?P<rid>\d+)/undo", self.tracker_undo)
        r("GET", r"/api/disenchant", self.disenchant)
        r("GET", r"/api/upgrades", self.upgrades)
        r("POST", r"/api/upgrades/weights", self.upgrade_weights)
        r("GET", r"/api/my-auctions", lambda s, q, b: s.my_auctions())
        r("GET", r"/api/recipe-names", self.recipe_names)
        r("GET", r"/api/crafting", self.crafting)
        r("GET", r"/api/leveling", self.leveling)
        r("POST", r"/api/recipes/(?P<rid>\d+)/bands", self.set_bands)
        r("GET", r"/api/farming", lambda s, q, b: s.farming(self.market(s, q, True)))
        r("GET", r"/api/farming/route", self.route_plan)
        r("GET", r"/api/farming/route/active", lambda s, q, b: {"active": s.active_route()})
        r("POST", r"/api/farming/route/active", self.route_active)
        r("GET", r"/api/world", self.world)
        r("GET", r"/api/everloot", lambda s, q, b: {"sync": s.repo.get_setting("everloot_sync"),
                                                    "drops": s.repo.get_setting("everloot_drops"),
                                                    "enabled": App.everloot_worker is not None,
                                                    "has_key": bool(os.environ.get("EVERLOOT_API_KEY")),
                                                    "attribution": s.repo.get_setting("attribution.everloot")})
        r("POST", r"/api/everloot/sync", self.trigger_everloot)
        r("GET", r"/api/hub", self.hub_status)
        r("GET", r"/api/calibration", lambda s, q, b: s.calibration())
        r("POST", r"/api/calibration/refresh", lambda s, q, b: s.refresh_calibration())
        r("GET", r"/api/item-sales", lambda s, q, b: s.item_sales(self.market(s, q, True), _item_key(q), _int(q, "days", 30) or 30))
        r("GET", r"/api/own-sync", self.own_sync_status)
        r("POST", r"/api/own-sync", self.own_sync_update)
        r("POST", r"/api/autowatch/retry", self.autowatch_retry)
        r("GET", r"/api/sales", lambda s, q, b: s.sales(_int(q, "days") or 30))
        r("GET", r"/api/addon-data", lambda s, q, b: s.repo.get_setting("addon_data") or {"state": "not_written"})
        r("POST", r"/api/addon-data", self.addon_data_now)
        r("POST", r"/api/shopping-list/save", self.save_shopping_list)
        r("GET", r"/api/shopping-saved", self.saved_shopping_list)
        r("GET", r"/api/app-update", self.app_update)
        r("POST", r"/api/app-update/check", self.app_update_check)
        r("POST", r"/api/app-update/install", self.app_update_install)
        r("POST", r"/api/app-update/seen", self.app_update_seen)
        r("POST", r"/api/app-update/auto", self.app_update_auto)
        r("POST", r"/api/app-update/channel", self.app_update_channel)
        r("GET", r"/api/backups", self.backups)
        r("POST", r"/api/backups/create", self.backups_create)
        r("POST", r"/api/backups/restore", self.backups_restore)
        r("POST", r"/api/backups/keep", self.backups_keep)
        r("GET", r"/api/perf", self.perf)
        r("GET", r"/api/profile", self.profile)
        r("POST", r"/api/hub", self.hub_update)
        r("GET", r"/api/shuffles", lambda s, q, b: s.shuffles(
            self.market(s, q, True), character_id=_int(q, "character"), depth=_int(q, "depth", 3) or 3,
            min_roi=(_float(q, "min_roi") if q.get("min_roi") else 0.05), disenchant=q.get("disenchant", "1") != "0"))
        r("GET", r"/api/deals", self.deals)
        r("POST", r"/api/deals/seen", self.deals_seen)
        r("GET", r"/api/alert-settings", lambda s, q, b: {**__import__("goldintel.alerts", fromlist=["settings"]).settings(s.repo),
                                                         "discord_configured": bool(os.environ.get("DISCORD_WEBHOOK_URL"))})
        r("POST", r"/api/alert-settings", self.save_alert_settings)
        r("POST", r"/api/deals/test", self.test_notify)
        r("GET", r"/api/briefing", self.briefing)
        r("GET", r"/api/remote", lambda s, q, b: App.remote.status(s.repo) if App.remote else {"enabled": False})
        r("POST", r"/api/remote", self.remote_toggle)
        r("GET", r"/api/privacy", self.privacy_status)
        r("POST", r"/api/privacy/purge-names", self.privacy_purge_names)
        r("GET", r"/api/inventory-health", self.inventory_health)
        r("GET", r"/api/my-items", lambda s, q, b: s.my_items(self.market(s, q, False) if q.get("market") else s.default_market()))
        r("GET", r"/api/scorecard", lambda s, q, b: s.scorecard(self.market(s, q, True), _int(q, "days", 7) or 7))
        r("GET", r"/api/scorecard/rules", lambda s, q, b: s.scorecard_rules(self.market(s, q, True),
                                                                           max(1, min(30, _int(q, "days", 7) or 7))))
        r("GET", r"/api/capital-rank", self.capital_rank)
        r("POST", r"/api/capital-rank/crafts", self.capital_rank_crafts)
        r("GET", r"/api/vendor-flips", lambda s, q, b: s.vendor_flips_both(self.market(s, q, True)))
        r("GET", r"/api/shopping-list", self.shopping)
        r("GET", r"/api/cart", lambda s, q, b: cart_view(s.repo))
        r("POST", r"/api/cart", self.save_cart)
        r("POST", r"/api/cart/recheck", self.recheck_cart)
        r("GET", r"/api/guides", lambda s, q, b: s.guides(
            self.market(s, q, False) if q.get("market") else s.default_market(), category=q.get("category") or None,
            state=q.get("state") or None, level=_int(q, "level"), q=q.get("q", "")[:100],
            include_hidden=q.get("hidden") == "1"))
        r("GET", r"/api/guides/check", self.guide_check)
        r("POST", r"/api/guides/state", self.guide_state)
        r("POST", r"/api/guides/link", self.guide_link)
        r("POST", r"/api/guides/follow", self.guide_follow)
        r("POST", r"/api/guides/refresh", self.guide_refresh)
        r("GET", r"/api/secrets", lambda s, q, b: __import__("goldintel.secrets_store", fromlist=["status"]).status())
        r("POST", r"/api/secrets", self.save_secret)
        r("GET", r"/api/ledger",lambda s, q, b: s.ledger(_int(q, "days", 30), _int(q, "character")))
        r("POST", r"/api/ledger/manual", self.manual_tx)
        r("GET", r"/api/characters", lambda s, q, b: s.characters())
        r("GET", r"/api/characters/worth", self.characters_worth)
        r("GET", r"/api/portfolio", lambda s, q, b: s.portfolio())
        r("POST", r"/api/portfolio", self.add_position)
        r("POST", r"/api/portfolio/(?P<pid>\d+)/close", self.close_position)
        r("POST", r"/api/portfolio/(?P<pid>\d+)/delete", self.delete_position)
        r("GET", r"/api/watchlist", self.watchlist)
        r("POST", r"/api/watchlist", self.add_watch)
        r("POST", r"/api/watchlist/delete", self.del_watch)
        r("GET", r"/api/alerts", lambda s, q, b: s.repo.query("SELECT * FROM price_alert ORDER BY created_at DESC"))
        r("POST", r"/api/alerts", self.add_alert)
        r("POST", r"/api/alerts/(?P<aid>\d+)/delete", self.del_alert)
        r("GET", r"/api/settings", self.get_settings)
        r("GET", r"/api/db-compact", self.db_compact_status)
        r("POST", r"/api/db-compact", self.db_compact_start)
        r("POST", r"/api/settings", self.set_settings)
        r("POST", r"/api/import/savedvariables", self.import_sv)
        r("POST", r"/api/import/observations", self.import_obs)
        r("POST", r"/api/advisor/chat", self.chat)
        r("POST", r"/api/backfill/ahfyi", self.trigger_backfill)
        r("GET", r"/api/advisor/status", lambda s, q, b: provider_status(s.repo))
        r("GET", r"/api/advisor/history", lambda s, q, b: Advisor(s).history(q.get("conversation_id", "")))
        r("GET", r"/api/meta", lambda s, q, b: {"strategies": {k: v.__dict__ for k, v in STRATEGIES.items()},
                                                 "profiles": list(PROFILES)})

    ITEMS_MAX = 500

    @classmethod
    def _limit(cls, q: dict, default: int = 100) -> int:
        """`limit` clamped to 1..ITEMS_MAX (limit=-1 meant "everything": 18.6 s and 29 MB, GI-077)."""
        n = _int(q, "limit", default)
        return max(1, min(cls.ITEMS_MAX, default if n is None else n))

    def route(self, method: str, pattern: str, fn) -> None:
        self.routes.append((method, re.compile(f"^{pattern}$"), fn))

    REQUEST_CACHE_KB = 16384            # page cache of a request connection (the default 64 MB is per connection)

    def services(self) -> Services:
        svc = getattr(self.local, "svc", None)
        if svc is None:
            repo = SQLiteRepository(self.db_path)
            if self.db_path != ":memory:" and not getattr(self.local, "keep_conn", False):
                try:
                    repo.conn.execute(f"PRAGMA cache_size = -{self.REQUEST_CACHE_KB}")
                except Exception as exc:  # noqa: BLE001
                    log.warning("couldn't set the request cache size: %s", exc)
            svc = self.local.svc = Services(repo, self.clock)
        return svc

    def release_thread(self) -> None:
        """Close this thread's connection (GI-051): HTTP request threads are one-shot, and their
        connections used to stay open until garbage collection (77 open fds, 1.27 GB idle)."""
        svc = self.local.__dict__.pop("svc", None)
        repo = getattr(svc, "repo", None)
        conn = getattr(repo, "conn", None)
        if conn is None:
            return
        try:
            if conn.in_transaction:
                conn.rollback()
            repo.close()
        except Exception as e:  # noqa: BLE001
            log.debug("closing a request connection: %s", e)

    FLOW_FLAGS = ("supply building", "dump", "draining")

    def signals_flow(self, s: Services, q: dict, b: bytes):
        flag = q.get("flag") or None
        if flag and flag not in self.FLOW_FLAGS:
            raise ApiError(400, "flag must be one of: " + ", ".join(self.FLOW_FLAGS))
        days = _int(q, "days", 3) or 3
        if not 1 <= days <= 14:
            raise ApiError(400, "days out of range")
        return s.signals_flow(self.market(s, q, True), flag, days)

    # Hour of day (market/hours.py): tz = the browser's IANA zone, tzoffset = its offset in minutes east of UTC
    @staticmethod
    def _hours_args(q: dict) -> dict:
        tz = q.get("tz") or None
        if tz and not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", tz):
            raise ApiError(400, "bad tz")
        days = _int(q, "days", 30) or 30
        if not 7 <= days <= 30:
            raise ApiError(400, "days out of range (7-30)")
        return {"tz_name": tz, "tz_offset": _int(q, "tzoffset"), "days": days}

    def item_hours(self, s: Services, q: dict, b, key: str) -> dict:
        from ..market.hours import item_profile
        m = self.market(s, q, True)
        return self._hours_trust(s, m, item_profile(s.repo, m, key, s.clock(), **self._hours_args(q)))

    def house_hours(self, s: Services, q: dict, b) -> dict:
        from ..market.hours import house_profile
        m = self.market(s, q, True)
        return self._hours_trust(s, m, house_profile(s.repo, m, s.clock(), **self._hours_args(q)))

    HOURS_CONF = {"high": 0.8, "medium": 0.55, "low": 0.3}

    @classmethod
    def _hours_trust(cls, s: Services, market_id: str, out: dict) -> dict:
        """Trust fields of an hour-of-day profile (P3-03): the price pattern's confidence (no reliable
        pattern: 0.2), the age of the newest Blizzard snapshot of the house, an estimate."""
        from ..trust_rows import snapshot_trust
        if not out:
            return out
        p = out.get("price") or {}
        conf = cls.HOURS_CONF.get(p.get("confidence"), 0.2 if out.get("days") else 0.0)
        last = s.repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 "
                          "AND source!='ahfyi'", (market_id,))
        out["trust"] = snapshot_trust(conf, last["t"] if last else None, s.clock(),
                                      provisional=not out.get("available"), estimate=True)
        return out

    def market(self, s: Services, q: dict, required: bool = False) -> str | None:
        m = q.get("market") or s.default_market()
        if m and s.repo.get_market(m) is None:
            raise ApiError(404, f"unknown market {m}")
        if required and not m:
            raise ApiError(409, "no market data yet: import a scan or run a sync first")
        return m

    # Heavy read-only pages are cached until the data changes (new batch, rollup or game data) or for
    # CACHE_TTL_S at most, so switching between sections is instant. Any POST clears the cache.
    CACHEABLE = re.compile(r"^/api/(overview|items|flips|cross-ah|crafting|leveling|farming|world|shuffles|ledger|"
                           r"characters|portfolio|vendor-flips|swing|flip-tracker|craft-tracker|events/\d+/plan|shopping-list|hours|my-items|scorecard|briefing|sales|signals)(/|$)")
    CACHE_TTL_S = 300
    _cache_epoch = 0
    NO_INVALIDATE = frozenset({"/api/shopping-list/save", "/api/cart", "/api/deals/seen", "/api/addon-data",
                               "/api/app-update/check", "/api/app-update/seen", "/api/app-update/install",
                               "/api/app-update/auto", "/api/craft-plan", "/api/craft-plan/clear",
                               "/api/cart/recheck"})   # change no page data          # bumped by background jobs that change results without a new batch

    def _fingerprint(self, s) -> str:
        r = s.repo.one("""SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                                 (SELECT value FROM user_setting WHERE key='rollup_version') p,
                                 (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                                 (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                                 (SELECT COUNT(*) FROM recipe) r,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                                 (SELECT value FROM user_setting WHERE key='hub.recipes_sha') k,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM trainer_service) tr""")
        return "|".join(str(r[k]) for k in ("b", "p", "t", "f", "r", "g", "k", "tr")) + f"|{App._cache_epoch}"

    _active = 0                         # dashboard requests in progress (the warmer yields to them, GI-052)
    _waiting = 0                        # ... of which waiting for a page someone else is building
    _active_lock = threading.Lock()
    _idle_since = 0.0

    @classmethod
    def busy(cls) -> bool:
        """A dashboard request is running (not just waiting for a build the warmer may be doing)."""
        return cls._active - cls._waiting > 0

    @classmethod
    def quiet_for(cls) -> float:
        """Seconds since the last dashboard request ended (0 while one is running)."""
        return 0.0 if cls.busy() else time.monotonic() - cls._idle_since

    def dispatch(self, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                 seen_at: float | None = None):
        if not warming:
            with App._active_lock:
                App._active += 1
            try:
                return self._dispatch_tx(method, path, query, body, warming=warming, seen_at=seen_at)
            finally:
                with App._active_lock:
                    App._active -= 1
                    App._idle_since = time.monotonic()
        return self._dispatch_tx(method, path, query, body, warming=warming, seen_at=seen_at)

    def _dispatch_tx(self, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                     seen_at: float | None = None):
        s = self.services()
        try:
            return self._dispatch(s, method, path, query, body, warming=warming, seen_at=seen_at)
        except BaseException:
            # a handler that failed must not have half its writes committed below (GI-011)
            conn = getattr(s.repo, "conn", None)
            if conn is not None and conn.in_transaction:
                log.warning("%s %s failed with a write open; rolling it back", method, path)
                try:
                    conn.rollback()
                except Exception as exc:  # noqa: BLE001
                    log.warning("rollback after a failed handler: %s", exc)
            raise
        finally:
            # A request must never leave a write open: SQLite keeps the whole database locked for
            # every other writer (imports, syncs, the cart) until it's committed.
            conn = getattr(s.repo, "conn", None)
            if conn is not None and conn.in_transaction:
                log.warning("%s %s left a transaction open; committing it", method, path)
                try:
                    conn.commit()
                except Exception as e:  # noqa: BLE001
                    log.error("commit after %s %s failed: %s", method, path, e)
                    try:
                        conn.rollback()
                    except Exception as exc:  # noqa: BLE001
                        log.warning("rollback after a failed commit: %s", exc)

    def compute_get(self, path: str, query: dict):
        """A GET route's result computed directly, without the response cache (the warm process)."""
        s = self.services()
        for m, pat, fn in self.routes:
            mt = pat.match(path) if m == "GET" else None
            if mt:
                return fn(s, query, b"", **mt.groupdict())
        raise ApiError(404, "not found")

    def release_open_write(self) -> None:
        """Commit what a read route left open (as dispatch does), so nothing holds SQLite's lock."""
        conn = getattr(getattr(getattr(self.local, "svc", None), "repo", None), "conn", None)
        if conn is not None and conn.in_transaction:
            try:
                conn.commit()
            except Exception:  # noqa: BLE001
                conn.rollback()

    warm_process = None                 # api/warmproc.WarmProcess when pages are pre-built in a child

    def _invalidate(self) -> None:
        with self._lock:                                 # GB-110: never mutate the LRU outside its lock
            self._cache.clear()
        from ..services import bump_settings_epoch
        bump_settings_epoch()
        if self.warmer:
            self.warmer.poke()                           # rebuild what the dashboard just showed

    def _dispatch(self, s, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
                  seen_at: float | None = None):
        if method != "GET" and path not in self.NO_INVALIDATE:
            # Invalidate after the write, not before: a page built while the write runs must not be
            # cached as current for 5 minutes (GI-050). Also on failure (it may have written part).
            try:
                return self._route(s, method, path, query, body, warming=warming, seen_at=seen_at)
            finally:
                self._invalidate()
        return self._route(s, method, path, query, body, warming=warming, seen_at=seen_at)

    def _route(self, s, method: str, path: str, query: dict, body: bytes, *, warming: bool = False,
               seen_at: float | None = None):
        for m, pat, fn in self.routes:
            if m != method:
                continue
            mt = pat.match(path)
            if mt:
                for k, v in mt.groupdict().items():      # ids in the path: SQLite can't bind > 2^63 (GB-114)
                    n = re.match(r"\d+", v or "")
                    if n and (len(n.group()) > 19 or int(n.group()) > SQLITE_MAX):
                        raise ApiError(400, f"{k} is out of range", k)
                if method == "GET" and self.CACHEABLE.match(path) and query.get("ai") != "1":
                    return self._cached(s, path, query, lambda: fn(s, query, body, **mt.groupdict()), warming, seen_at)
                return fn(s, query, body, **mt.groupdict())
        raise ApiError(404, "not found")

    # Serve-then-refresh: a page whose cached copy is out of date comes back at once and is rebuilt in
    # the background, as long as that copy is still at least as new as what the dashboard is showing
    # (`seen_at`: when you last loaded or clicked "New prices — refresh"). Switching tabs never waits
    # for a rebuild just because new data arrived; the refresh button still gets you the new numbers.
    STALE_MAX_S = 1800

    WAIT_MAX_S = 900                    # a waiter gives up (503) rather than build the same page twice
    WAIT_POLL_S = 30.0
    CACHE_MAX_ENTRIES = 300
    CACHE_MAX_BYTES = 96 * 1024 * 1024  # estimated JSON size of everything cached (GI-051)
    CACHE_ITEM_MAX_BYTES = 12 * 1024 * 1024

    def _cached(self, s, path: str, query: dict, compute, warming: bool, seen_at: float | None = None):
        """One build per key at a time (GI-050): concurrent requests wait for the build in progress
        (however long it takes, up to WAIT_MAX_S) instead of starting their own after 2 x 60 s, and
        only the builder removes its in-flight marker. A copy at least as new as what the dashboard
        shows is served at once while a rebuild runs (stale-while-wait)."""
        key = (path, tuple(sorted(query.items())))
        if not warming:
            with self._lock:                              # the warmer recomputes these after new data
                self._recent[key] = (path, dict(query))
                self._recent.move_to_end(key)
                self._recent_at[key] = time.monotonic()
                while len(self._recent) > 30:
                    old, _ = self._recent.popitem(last=False)
                    self._recent_at.pop(old, None)
        fp = self._fingerprint(s)
        give_up = time.monotonic() + self.WAIT_MAX_S
        self.local.built_at = time.time()
        while True:
            hit = self._cache.get(key)
            now = time.monotonic()
            if hit and hit[0] == fp and now - hit[1] < self.CACHE_TTL_S:
                self._touch(key)
                return self._served(hit, warming)
            if hit and not warming and now - hit[1] < self.STALE_MAX_S and (
                    hit[0] == fp or (seen_at is not None and hit[3] >= seen_at)):
                self._refresh_later(key, path, query)
                return self._served(hit, warming)
            with self._lock:
                ev = self._inflight.get(key)
                mine = ev is None
                if mine:
                    ev = self._inflight[key] = threading.Event()
                    ev.error = ev.result = None
            if mine:
                break
            left = give_up - time.monotonic()
            if left <= 0:
                raise ApiError(503, "this page is still being built (it takes long on a big database); try again shortly")
            if not warming:
                with App._active_lock:
                    App._waiting += 1
            try:
                done = ev.wait(min(left, self.WAIT_POLL_S))
            finally:
                if not warming:
                    with App._active_lock:
                        App._waiting -= 1
            if done:
                if ev.error is not None:
                    raise ev.error                        # the build everyone waited for failed: same answer
                if ev.result is not None and getattr(ev, "fp", None) == fp:
                    return ev.result                      # e.g. too big to cache: still built only once
        try:
            out = self._store(key, fp, compute)
            ev.result, ev.fp = out, fp
            return out
        except Exception as e:
            ev.error = e
            raise
        finally:
            with self._lock:
                if self._inflight.get(key) is ev:         # only the builder removes its own marker
                    del self._inflight[key]
            ev.set()

    def _served(self, hit, warming: bool):
        """A cached page as of now (GB-039): ages moved on by the time since it was built, `stale`
        re-evaluated; the build time goes out in the X-GI-Built-At header."""
        self.local.built_at = hit[3]
        if warming:
            return hit[2]
        from .ages import shift_ages
        return shift_ages(hit[2], int(time.time() - hit[3]))

    def _touch(self, key) -> None:
        with self._lock:                                 # GB-110: _store iterates the LRU under this lock
            try:
                self._cache.move_to_end(key)
            except (KeyError, AttributeError):
                pass

    def _store(self, key, fp, compute):
        started = time.time()
        out = compute()
        size = _approx_size(out)
        if size > self.CACHE_ITEM_MAX_BYTES:              # too big to keep: computed, served, not cached
            with self._lock:
                self._cache.pop(key, None)
            return out
        with self._lock:
            self._cache[key] = (fp, time.monotonic(), out, started)
            self._cache_sizes[key] = size
            self._touch(key)
            total = sum(self._cache_sizes.get(k, 0) for k in self._cache)
            while self._cache and (len(self._cache) > self.CACHE_MAX_ENTRIES or total > self.CACHE_MAX_BYTES):
                old = next(iter(self._cache))             # least recently used first
                if old == key:
                    break
                self._cache.pop(old, None)
                total -= self._cache_sizes.pop(old, 0)
            for k in [k for k in self._cache_sizes if k not in self._cache]:
                del self._cache_sizes[k]
        return out

    def _refresh_later(self, key, path: str, query: dict) -> None:
        """Rebuild one page on a background thread (its own database connection: they're per thread)."""
        with self._lock:
            if key in self._inflight or key in self._refreshing:
                return
            self._refreshing.add(key)

        def run() -> None:
            try:
                wp = self.warm_process
                if wp is not None:                    # built in the warm process: the server keeps its CPU
                    s = self.services()
                    self._cached(s, path, dict(query), lambda: wp.build(path, dict(query)), True)
                else:
                    self.dispatch("GET", path, dict(query), b"", warming=True)
            except Exception as e:  # noqa: BLE001 - the next visit computes it in the foreground
                log.debug("background refresh %s failed: %s", path, e)
            finally:
                with self._lock:
                    self._refreshing.discard(key)
                self.release_thread()
        threading.Thread(target=run, daemon=True, name="page-refresh").start()

    def is_warm(self, key, fp) -> bool:
        """Built from the current data. Age alone doesn't make the warmer rebuild a page (it rebuilt ~20
        pages every few minutes with nothing new): an old copy is served and refreshed on visit."""
        hit = self._cache.get(key)
        return bool(hit and hit[0] == fp and time.monotonic() - hit[1] < self.STALE_MAX_S)

    # handlers ---------------------------------------------------------------
    def status(self, s, q, b):
        st = s.status(full=q.get("full") != "0")
        st["autowatch"] = s.repo.get_setting("autowatch")
        st["workers"] = supervisor.status()          # heartbeat, last error, state per background worker
        st["workers_down"] = supervisor.problems()
        st["writer"] = WRITER.status()               # who writes now, who waits, paused for Compact
        if App.db_path and App.db_path != ":memory:":
            from .. import backup as _bk
            st["pre_migrate_skipped"] = _bk.pre_migrate_skipped(App.db_path)   # GB-093: sticky until a good backup
        st["warm_process"] = self.warm_process.status() if self.warm_process else None
        # the scheduled Blizzard sync (GOLDINTEL_SYNC_MINUTES): its last result or error, shown on Settings (GB-124)
        st["last_scheduled_sync"] = s.repo.get_setting("last_scheduled_sync")
        return st

    def version(self, s, q, b):
        """Cheap fingerprints the dashboard polls. `game` changes when your own addon data arrives;
        `market` when prices change (scans, Blizzard sync, auctionhouse.fyi backfill)."""
        r = s.repo.one(
            """SELECT (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                      (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                      (SELECT COUNT(*) FROM character) c,
                      (SELECT COUNT(*) FROM recipe) r,
                      (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source='addon') a,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                      (SELECT value FROM user_setting WHERE key='rollup_version') p""")
        aw = s.repo.get_setting("autowatch") or {}
        bf = s.repo.get_setting("ahfyi_backfill") or {}
        game = "-".join(str(r[k]) for k in ("t", "f", "c", "r", "g", "a"))
        market = f"{r['b']}-{r['p']}"
        return {"version": f"{game}|{market}", "game": game, "market": market,
                "last_import": aw.get("imported_at"), "watch_state": aw.get("state"),
                "backfill": {"state": bf.get("state"), "done": bf.get("done"), "total": bf.get("total")},
                "workers_down": supervisor.problems(),
                "writer_paused": WRITER.paused(),
                "boot": App.BOOT,          # changes when the app restarts (e.g. after an update): the page reloads
                "app_version": app_version(), "addon_version": addon_version()}   # one source: the TOC (GI-083)          # changes when the app restarts (e.g. after an update): the page reloads

    def flips(self, s, q, b):
        st = q.get("strategy", "balanced")
        if st not in STRATEGIES:
            raise ApiError(400, "unknown strategy")
        short = None
        if q.get("short") in ("0", "1"):
            short = q["short"] == "1"       # (viewing never saves it: the page saves it when you tick the box)
        return s.flips(self.market(s, q, True), st, short_history=short)

    def capital_plan(self, s, q, b):
        d = _json(b)
        rules = CapitalRules(bankroll=as_money(d.get("bankroll"), "bankroll", required=True), reserve=as_money(d.get("reserve"), "reserve", default=0),
                             max_total=as_money(d.get("max_total") or None, "max_total"),
                             max_per_item=as_money(d.get("max_per_item") or None, "max_per_item"),
                             max_per_item_pct=as_float(d.get("max_per_item_pct"), "max_per_item_pct", default=0.25),
                             min_profit=as_money(d.get("min_profit"), "min_profit", default=0),
                             min_roi=as_float(d.get("min_roi"), "min_roi", default=0.0),
                             risk_tolerance=choice(d.get("risk_tolerance"), "risk_tolerance", ("low", "medium", "high"),
                                                   default="medium"))
        if not 0 < rules.max_per_item_pct <= 1:
            raise ApiError(400, "invalid max_per_item_pct or risk_tolerance", "max_per_item_pct")
        # an unknown strategy reached STRATEGIES[...] (KeyError -> 500) (SVC-010 / GB-114)
        strategy = choice(d.get("strategy"), "strategy", tuple(STRATEGIES), default="balanced")
        return s.capital_plan(self.market(s, q, True), strategy, rules)

    def capital_rank(self, s, q, b):
        src = q.get("source", "flips")
        st = q.get("strategy", "balanced")
        if src not in ("flips", "cross") or st not in STRATEGIES:
            raise ApiError(400, "source must be flips|cross and strategy a known strategy")
        try:
            bank = parse_money(q["bankroll"]) if q.get("bankroll") else None
        except ValueError:
            raise ApiError(400, "bankroll: enter an amount like 250g") from None
        ip, gp = _float(q, "item_pct"), _float(q, "group_pct")
        if any(v is not None and not 0 < v <= 1 for v in (ip, gp)):
            raise ApiError(400, "item_pct and group_pct must be between 0 and 1")
        return s.capital_rank(self.market(s, q, True), src, strategy=st, bankroll=bank, max_item_pct=ip,
                              max_group_pct=gp, include_demoted=q.get("demoted") == "1",
                              include_check=q.get("check") == "1")

    def capital_rank_crafts(self, s, q, b):
        """Profit per gold per day and quarter-Kelly sizes for the crafts of a budget plan you have
        on screen (body: {crafts: [...], bankroll?}); nothing is re-priced."""
        from ..flipping import capital
        d = _json(b) or {}
        try:
            crafts = [{"recipe_id": as_int(c["recipe_id"], "recipe_id", required=True), "name": str(c.get("name") or "")[:80],
                       "crafts": as_int(c["crafts"], "crafts", required=True), "cost": as_int(c["cost"], "cost", required=True),
                       "profit": as_int(c["profit"], "profit", required=True), "output_item": as_int(c.get("output_item"), "output_item"),
                       "days_to_sell": as_float(c.get("days_to_sell"), "days_to_sell", lo=0)}
                      for c in d.get("crafts") or []][:200]
            bank = as_money(d.get("bankroll") or None, "bankroll")
        except (KeyError, TypeError, AttributeError) as e:
            raise ApiError(400, f"bad crafts: {e}") from None
        return capital.rank(s, capital.rows_from_crafts([c for c in crafts if c["crafts"] > 0]), "crafts",
                            bankroll_override=bank)

    def crafting(self, s, q, b):
        method = q.get("method", "current")
        if method not in ("current", "historical", "user"):
            raise ApiError(400, "method must be current|historical|user")
        costs = {int(k): int(v) for k, v in (s.repo.get_setting("user_costs", {}) or {}).items()}
        share = q.get("max_share")
        out = s.crafting(self.market(s, q, True), character_id=_int(q, "character"), method=method,
                          capital=_int(q, "capital"), user_costs=costs, budget=_int(q, "budget"),
                          sell_days=max(1, min(14, _int(q, "sell_days", 3))),
                          max_share=min(1.0, max(0.05, as_float(share, "max_share"))) if share else 0.5,
                          use_held=q.get("use_held", "1") != "0", plan_profession=q.get("profession") or None,
                          include_unverified=q.get("unverified") == "1",
                          include_unlisted=q.get("unlisted") == "1",
                          catalog=q.get("catalog", "1") != "0",       # recipes you haven't captured, flagged
                          exclude=_id_set(q.get("exclude")), prefer=_id_set(q.get("prefer")),
                          max_crafts=(_int(q, "max_crafts") or None))
        # the result is shared (services memo, GI-107): this page changes only its own shallow copies
        out = {**out}
        if q.get("rank") == "capital" and out.get("budget_plan"):
            # profit per gold per day and quarter-Kelly sizes for the planned crafts (flipping/capital.py)
            from ..flipping import capital
            out["budget_plan"] = {**out["budget_plan"], "capital_time": capital.rank(
                s, capital.rows_from_crafts(out["budget_plan"]["crafts"]), "crafts",
                bankroll_override=_money_or_none(q.get("bankroll")))}
        # the page shows the lists, not every recipe in full (that was ~8 MB): "all" stays server-side
        out.pop("all", None)
        if isinstance(out.get("unprofitable"), list):
            out["unprofitable"] = out["unprofitable"][:150]
        return out

    def craft_plan(self, s, q, b):
        """The crafting plan you saved, with progress: crafts made since (addon craft log) and
        materials bought for it (cart)."""
        p = s.repo.get_setting("craft_plan")
        if not p:
            return {"plan": None}
        made = {r["recipe_id"]: r["n"] for r in s.repo.query(
            "SELECT recipe_id, SUM(crafts) n FROM craft_log WHERE occurred_at>=? GROUP BY recipe_id", (p["saved_at"],))}
        bought = s.repo.get_setting("cart.bought") or {}
        cart = {c["k"]: c for c in s.repo.get_setting("cart") or []}
        for c in p["crafts"]:
            c["made"] = min(c["crafts"], made.get(c["recipe_id"], 0))
        for m in p["shopping"]:
            m["bought"] = sum(int(bought.get(k) or 0) for k in m.get("cart_keys", []) if k in cart)
            m["in_cart"] = any(k in cart for k in m.get("cart_keys", []))
        return {"plan": p}

    def craft_plan_save(self, s, q, b):
        body = _json(b) or {}
        p = body.get("plan") or {}
        if not isinstance(p, dict):
            raise bad("plan", "plan must be an object")
        try:
            crafts = [{"recipe_id": int(c["recipe_id"]), "name": str(c["name"])[:80], "profession": c.get("profession"),
                       "crafts": int(c["crafts"]), "units": float(c.get("units") or 0), "output_item": c.get("output_item"),
                       "output_name": str(c.get("output_name") or "")[:80], "crafter": c.get("crafter"),
                       "crafters": [str(x)[:40] for x in (c.get("crafters") or [])][:8],
                       "cost": int(c.get("cost") or 0), "profit": int(c.get("profit") or 0)} for c in p.get("crafts", [])][:60]
            shopping = [{"item_id": int(m["item_id"]), "name": str(m.get("name") or "")[:80], "need": int(m["need"]),
                         "have": int(m.get("have") or 0), "buy": int(m["buy"]), "pay_up_to": m.get("pay_up_to"),
                         "source": m.get("source"), "est_cost": m.get("est_cost"),
                         "for": [{"recipe": str(f["recipe"])[:80], "crafts": int(f["crafts"]), "qty": int(f.get("qty") or 0)}
                                 for f in m.get("for", [])][:10],
                         "cart_keys": [str(k)[:24] for k in m.get("cart_keys", [])][:10],
                         "send_to": [str(x)[:40] for x in (m.get("send_to") or [])][:6],
                         "held_by": {str(k)[:40]: int(v) for k, v in (m.get("held_by") or {}).items()}} for m in p.get("shopping", [])][:120]
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as e:
            raise ApiError(400, f"bad plan: {e}") from None
        try:
            plan = {"saved_at": now_ms(), "market_id": p.get("market_id"), "budget": int(p.get("budget") or 0),
                    "spend": int(p.get("spend") or 0), "profit": int(p.get("profit") or 0),
                    "crafts": crafts, "shopping": shopping}
        except (TypeError, ValueError) as e:
            raise ApiError(400, f"bad plan: {e}") from None
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"craft_plan": plan}), "craft plan")
        return self.craft_plan(s, q, b)

    def craft_plan_clear(self, s, q, b):
        s.repo.set_setting("craft_plan", None)
        s.repo.commit()
        return {"plan": None}

    def disenchant(self, s, q, b):
        try:
            roi = float(q.get("min_roi") or 0.10)
        except ValueError:
            raise ApiError(400, "min_roi must be a number") from None
        return s.disenchant_finder(self.market(s, q, True), min_roi=max(0.0, min(5.0, roi)))

    def upgrades(self, s, q, b):
        """Upgrades for you: AH items that beat what a character wears (gear/upgrades.py)."""
        from ..gear.upgrades import upgrades
        cid = _int(q, "character_id")
        m = q.get("market") or None
        if m and s.repo.get_market(m) is None:
            raise ApiError(404, f"unknown market {m}")
        slot = q.get("slot") or None
        from ..gear.rules import FILTER_SLOTS
        if slot and slot not in FILTER_SLOTS:
            raise ApiError(400, "slot must be one of: " + ", ".join(FILTER_SLOTS))
        out = upgrades(s, cid, m, neutral=q.get("neutral") == "1", slot=slot,
                       max_price=_int(q, "max_price"), discount_only=q.get("discount_only") == "1",
                       level_ahead=max(0, min(3, _int(q, "level_ahead", 0) or 0)))
        _buy_trust(s, (out or {}).get("rows") or [])
        _buy_trust(s, (out or {}).get("vary") or [])
        return out

    def upgrade_weights(self, s, q, b):
        """Save your stat weights for a class and spec ({class, spec, weights}); weights null = back to the defaults."""
        from ..gear.upgrades import save_weights
        d = _json(b)
        w = d.get("weights")
        if w is not None and not isinstance(w, dict):
            raise ApiError(400, "weights must be an object of stat -> number, or null")
        try:
            return save_weights(s.repo, str(d.get("class") or "").upper(), str(d.get("spec") or ""), w)
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def tracker_remove(self, s, q, b):
        """Take bought/crafted units off the Flip or Craft Tracker: used, disenchanted, given away..."""
        from ..flipping.tracker import REASONS
        d = _json(b)
        tracker = choice(d.get("tracker"), "tracker", ("flip", "craft"))
        reason = choice(d.get("reason"), "reason", tuple(REASONS))
        if tracker is None or reason is None:
            raise ApiError(400, f"tracker must be flip or craft, reason one of {', '.join(REASONS)}")
        item, qty = as_int(d.get("item_id"), "item_id"), as_int(d.get("quantity"), "quantity")
        if item is None or qty is None:
            raise ApiError(400, "item_id and quantity are required")
        if qty <= 0:
            raise ApiError(400, "quantity must be at least 1", "quantity")
        value = as_money(d.get("value"), "value")       # "got back" text the parser can't read was a 500
        note = str(d.get("note") or "")[:200] or None
        with self.write_lock:
            rid = s.repo.conn.execute(
                "INSERT INTO tracker_removal (tracker, item_id, quantity, reason, value, note, created_at) VALUES (?,?,?,?,?,?,?)",
                (tracker, item, qty, reason, value, note, s.clock())).lastrowid
            s.repo.commit()
        return {"ok": True, "removal_id": rid}

    def tracker_undo(self, s, q, b, rid):
        with self.write_lock:
            n = s.repo.conn.execute("DELETE FROM tracker_removal WHERE removal_id=?", (int(rid),)).rowcount
            s.repo.commit()
        if not n:
            raise ApiError(404, "no such removal")
        return {"ok": True}

    def recipe_names(self, s, q, b):
        """Recipe picker (Shopping List): id, name, profession of your characters' recipes. The page used
        the whole crafting evaluation (8 MB, up to a minute) just for this list."""
        return [{"recipe_id": r["recipe_id"], "name": r["name"], "profession": r["profession"]} for r in s.repo.query(
            """SELECT r.recipe_id, r.name, p.name profession FROM recipe r LEFT JOIN profession p USING (profession_id)
               ORDER BY r.name""")]

    def leveling(self, s, q, b):
        try:
            cur = q.get("current")
            return s.leveling(self.market(s, q, True), _int(q, "character") or None, q.get("profession", ""),
                              _int(q, "target", 150), current=int(cur) if cur and cur.isdigit() else None,
                              known_only=q.get("known_only") == "1",
                              credit=q.get("credit") if q.get("credit") in ("none", "vendor", "ah", "de", "best") else "vendor",
                              exclude={int(x) for x in (q.get("exclude") or "").split(",") if x.strip().isdigit()},
                              objective=q.get("objective") if q.get("objective") in ("gold", "crafts", "balanced") else "gold")
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def set_bands(self, s, q, b, rid):
        """Your own skill colours for a recipe (when the game shows different ones): used by the planner
        instead of the database's, and filled into your recipe if a character knows it."""
        d = _json(b)
        for k in ("orange", "yellow", "green", "grey"):        # a missing or text field was a 500 (GB-114)
            if d.get(k) in (None, ""):
                raise bad(k, f"{k} is required (the skill where the recipe turns {k})")
        vals = [as_int(d[k], k, lo=0, hi=1000) for k in ("orange", "yellow", "green", "grey")]
        if not vals[0] <= vals[1] <= vals[2] <= vals[3]:
            raise ApiError(400, "bands must satisfy orange <= yellow <= green <= grey")
        def write() -> None:                   # GB-098: the override and the recipe in ONE transaction
            ov = s.repo.get_setting("recipe_band_overrides") or {}
            ov[str(int(rid))] = vals
            s.repo.conn.execute("INSERT INTO user_setting (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE "
                                "SET value=excluded.value", ("recipe_band_overrides", json.dumps(ov)))
            s.repo.conn.execute("UPDATE recipe SET skill_orange=?, skill_yellow=?, skill_green=?, skill_grey=? "
                                "WHERE recipe_id=?", (*vals, int(rid)))
        self._user_write(s, write, "skill colours")
        return {"ok": True}

    def world(self, s, q, b):
        """Maps that have positions, and what can be farmed on each with its materials."""
        return s.world(_int(q, "map_id"), self.market(s, q, False) if q.get("market") else s.default_market(),
                       level_min=_int(q, "level_min"), level_max=_int(q, "level_max"),
                       include_unknown_level=q.get("unknown_level", "1") != "0", drops_only=q.get("drops_only") == "1")

    def route_active(self, s, q, b):
        b = _json(b) or {}
        if b.get("clear"):
            s.set_active_route(None)
        else:
            refs = []
            for part in b.get("refs") or []:
                kind, _, ref = str(part).partition(":")
                if kind in ("npc", "object", "node") and ref.isdigit():
                    refs.append((kind, int(ref)))
            if _int(b, "map_id") is None or not refs:
                raise ApiError(400, "map_id and refs are required")

            def f(k):
                try:
                    return float(b[k]) if b.get(k) not in (None, "") else None
                except (TypeError, ValueError):
                    return None
            try:
                s.set_active_route({"map_id": int(b["map_id"]), "refs": refs, "name": b.get("name"),
                                    "w": f("w"), "h": f("h"), "speed": f("speed")})
            except ValueError as e:
                raise ApiError(400, str(e)) from None
        if App.datafile_worker:
            App.datafile_worker.trigger()
        return {"active": s.active_route()}

    def route_plan(self, s, q, b):
        map_id = _int(q, "map_id")
        refs = []
        for part in q.get("refs", "").split(","):
            kind, _, ref = part.partition(":")
            if kind in ("npc", "object", "node") and ref.isdigit():
                refs.append((kind, int(ref)))
        if map_id is None or not refs:
            raise ApiError(400, "map_id and refs are required")

        def num(k):
            v = q.get(k)
            if v in (None, ""):
                return None
            try:
                f = float(v)
            except ValueError:
                raise ApiError(400, f"{k} must be a number") from None
            if not 0 < f < 1_000_000:
                raise ApiError(400, f"{k} out of range")
            return f
        return s.farm_route(self.market(s, q, False) if q.get("market") else s.default_market(), map_id, refs,
                            w=num("w"), h=num("h"), speed=num("speed"), gather_s=num("gather_s"), kill_s=num("kill_s"))

    def manual_tx(self, s, q, b):
        d = _json(b)
        try:
            amount = as_money(d.get("amount"), "amount", allow_negative=True, required=True)
            tx = ledger.TxIn(_int(d, "character_id"), as_int(d.get("occurred_at") or None, "occurred_at", default=self.clock()),
                             amount, as_str(d.get("category"), "category", default="adjustment", max_len=40), "manual",
                             as_str(d.get("ref") or None, "ref", max_len=200) or f"manual:{now_ms()}", 1.0,
                             _int(d, "item_id"), _int(d, "quantity"))
            if tx.character_id is not None and s.repo.one("SELECT 1 FROM character WHERE character_id=?", (tx.character_id,)) is None:
                raise bad("character_id", "unknown character")
            with self.write_lock:
                res = ledger.record(s.repo, tx)
                s.repo.commit()
        except (KeyError, ValueError) as e:
            raise ApiError(400, str(e)) from None
        return {"result": res}

    def add_position(self, s, q, b):
        d = _json(b)
        try:
            vals = (_int(d, "character_id"), as_str(d["market_id"], "market_id"), str(d["item_key"]),
                    as_int(d["quantity"], "quantity"), as_money(d["unit_cost"], "unit_cost"),
                    as_int(d.get("acquired_at") or None, "acquired_at", default=self.clock()), "manual")
            if vals[4] is None:
                raise bad("unit_cost", "unit_cost is required")
            if vals[3] is None:
                raise bad("quantity", "quantity is required")
        except (KeyError, ValueError) as e:
            raise ApiError(400, f"invalid position: {e}") from None
        if s.repo.get_market(vals[1]) is None or vals[3] <= 0:
            raise ApiError(400, "unknown market or bad quantity")
        with self.write_lock:
            s.repo.conn.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, "
                                "acquired_at, source) VALUES (?,?,?,?,?,?,?)", vals)
            s.repo.commit()
        return {"ok": True}

    CLOSE_STATUS = ("sold", "written_off")

    def close_position(self, s, q, b, pid):
        """Close (part of) an open position: sold at a unit price, or written off (realised result
        recorded on the closed row). unit_sale is what you got per unit; with sold_via "ah" it's the
        AH price and the house's AH cut comes off (rounded down per unit: never more than you got).
        A partial close splits the position: the closed units become their own row."""
        d = _json(b)
        pos = s.repo.one("SELECT * FROM portfolio_position WHERE position_id=?", (int(pid),))
        if pos is None:
            raise ApiError(404, "no such position")
        if pos["status"] != "open":
            raise ApiError(409, "that position is already closed")
        status = d.get("status") or "sold"
        if status not in self.CLOSE_STATUS:
            raise ApiError(400, "status must be sold or written_off")
        qty = d.get("quantity")
        try:
            qty = pos["quantity"] if qty in (None, "") else int(qty)
        except (TypeError, ValueError):
            raise ApiError(400, "quantity must be a whole number") from None
        if not 1 <= qty <= pos["quantity"]:
            raise ApiError(400, f"quantity must be 1-{pos['quantity']}")
        unit = 0
        if status == "sold":
            try:
                raw = d["unit_sale"]
                unit = int(raw) if isinstance(raw, int) and not isinstance(raw, bool) else parse_money(str(raw))
            except (KeyError, ValueError, TypeError):
                raise ApiError(400, "unit_sale: the price you sold at per unit, e.g. 1g 20s", "unit_sale") from None
            if unit > SQLITE_MAX:
                raise ApiError(400, "unit_sale is out of range", "unit_sale")
            if unit < 0:
                raise ApiError(400, "unit_sale can't be negative")
            via = d.get("sold_via") or "ah"
            if via not in ("ah", "net"):
                raise ApiError(400, "sold_via must be ah (AH price, cut taken off) or net (what you received)")
            if via == "ah" and unit:
                from ..fees import ah_cut
                from ..services import FEES
                unit -= ah_cut(unit, s.house_type(pos["market_id"]), FEES)[0]
        closed_at = _int(d, "closed_at") or self.clock()
        if closed_at < pos["acquired_at"]:
            raise ApiError(400, "closed_at is before the position was acquired")

        def write():
            c = s.repo.conn
            if qty == pos["quantity"]:
                c.execute("UPDATE portfolio_position SET status=?, closed_at=?, unit_sale=? WHERE position_id=? AND status='open'",
                          (status, closed_at, unit, pos["position_id"]))
                return pos["position_id"]
            c.execute("UPDATE portfolio_position SET quantity=quantity-? WHERE position_id=? AND status='open' AND quantity>?",
                      (qty, pos["position_id"], qty))
            cur = c.execute("INSERT INTO portfolio_position (character_id, market_id, item_key, quantity, unit_cost, acquired_at, "
                            "status, closed_at, unit_sale, source) VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (pos["character_id"], pos["market_id"], pos["item_key"], qty, pos["unit_cost"], pos["acquired_at"],
                             status, closed_at, unit, pos["source"]))
            return cur.lastrowid
        closed_id = self._user_write(s, write, "position close")
        return {"ok": True, "position_id": closed_id, "unit_sale": unit,
                "realized": (unit - pos["unit_cost"]) * qty}

    def delete_position(self, s, q, b, pid):
        """Remove a position entered by mistake (open or closed). Closing is for real sales."""
        if s.repo.one("SELECT 1 FROM portfolio_position WHERE position_id=?", (int(pid),)) is None:
            raise ApiError(404, "no such position")
        self._user_write(s, lambda: s.repo.conn.execute("DELETE FROM portfolio_position WHERE position_id=?", (int(pid),)),
                         "position removal")
        return {"ok": True}

    def watchlist(self, s, q, b):
        out = []
        for w in s.repo.query("SELECT * FROM watchlist ORDER BY created_at DESC"):
            pv = s.h.live_price(w["market_id"], w["item_key"], self.clock())
            out.append({**w, "value": pv.value, "live": pv.is_live, "observed_at": pv.observed_at,
                        "name": s.names([w["item_key"]]).get(w["item_key"])})
        return out

    def add_watch(self, s, q, b):
        d = _json(b)
        if s.repo.get_market(str(d.get("market_id") or "")) is None:
            raise ApiError(400, "unknown market")
        key = _item_key({"item": str(d.get("item_key") or "").strip()}, "item_key")   # "garbage!!" was accepted
        if len(key) > 64:
            raise ApiError(400, "item_key is required", "item_key")
        with self.write_lock:
            s.repo.conn.execute("INSERT OR REPLACE INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)",
                                (d["market_id"], key, self.clock()))
            s.repo.commit()
        return {"ok": True}

    def del_watch(self, s, q, b):
        """Stop watching an item at one market (GI-096: there was no way to remove one)."""
        d = _json(b)
        mk, key = str(d.get("market_id") or ""), str(d.get("item_key") or "")
        if not mk or not key:
            raise ApiError(400, "market_id and item_key are required")
        n = self._user_write(s, lambda: s.repo.conn.execute("DELETE FROM watchlist WHERE market_id=? AND item_key=?",
                                                            (mk, key)).rowcount, "watchlist change")
        if not n:
            raise ApiError(404, "that item isn't on your watchlist")
        return {"ok": True}

    def add_alert(self, s, q, b):
        d = _json(b)
        try:
            direction = d.get("direction")
            if direction in ("below", "above"):
                thr = parse_money(d["threshold"])
            elif direction == "pct_under_median":
                thr = int(str(d["threshold"]).strip().rstrip("%"))
                if not 1 <= thr <= 95:
                    raise ValueError("percent under the median must be 1-95")
            elif direction == "supply_below":
                thr = int(str(d["threshold"]).strip())
            else:
                raise ValueError("direction must be below, above, pct_under_median or supply_below")
            if thr <= 0 or thr > SQLITE_MAX or s.repo.get_market(as_str(d["market_id"], "market_id")) is None:
                raise ValueError("threshold must be > 0 and the market must exist")
            key = _item_key({"item": d.get("item_key")}, "item_key")    # "" was accepted (APP-009)
        except (KeyError, ValueError, TypeError) as e:
            raise ApiError(400, str(e), getattr(e, "field", None)) from None
        with self.write_lock:
            s.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                                "VALUES (?,?,?,?,?)", (d["market_id"], key, direction, thr, self.clock()))
            s.repo.commit()
        return {"ok": True}

    def del_alert(self, s, q, b, aid):
        with self.write_lock:
            s.repo.conn.execute("DELETE FROM price_alert WHERE alert_id=?", (int(aid),))
            s.repo.commit()
        return {"ok": True}

    SETTINGS = {"ruleset": ("pvp", "normal", "rp", "rppvp"), "default_market": None, "user_costs": None,
                "capital": None, "reserve": None, "llm": None, "flip.short_history": (True, False),
                "flip_strategy": tuple(STRATEGIES),     # the Flipping page's choice: deal alerts and the briefing follow it (GB-122)
                "privacy.cloud_llm": (True, False, None),
                "markets.per_realm": (True, False)}      # per-realm markets (markets.py): off until C-22
    # GB-160: default_market (read by every page without ?market=) and markets.per_realm (read by the
    # importer and the data file) have no dashboard control on purpose: the market picker remembers your
    # choice per browser, and per-realm filing waits for in-client check C-22. Both are API-only.

    def get_settings(self, s, q, b):
        return {k: s.repo.get_setting(k) for k in self.SETTINGS}

    def set_settings(self, s, q, b):
        """Validate every key first, then write them all in one transaction: an invalid key or value
        changes nothing (GI-077). A busy database is retried, not a lost edit (GI-017)."""
        d = _json(b)
        clean: dict = {}
        for k, v in d.items():
            if k not in self.SETTINGS:
                raise ApiError(400, f"unknown setting {k}")
            allowed = self.SETTINGS[k]
            if allowed and v not in allowed:
                raise ApiError(400, f"{k} must be one of {allowed}")
            if k == "default_market" and v is not None and (not isinstance(v, str) or (v and s.repo.get_market(v) is None)):
                raise ApiError(400, "unknown market")
            if k == "user_costs":
                if v is not None and not isinstance(v, dict):
                    raise ApiError(400, "user_costs must be an object {item_id: price}")
                try:
                    v = {str(int(i)): parse_money(c) for i, c in (v or {}).items()}
                except (TypeError, ValueError) as e:
                    raise ApiError(400, f"user_costs: {e}") from None
                if any(c is not None and (not isinstance(c, int) or c < 0) for c in v.values()):
                    raise ApiError(400, "user_costs: prices must be zero or more")
            if k in ("capital", "reserve") and v is not None:
                # the Flipping page's capital planner reads and saves these (GB-160); at least a sane amount
                if not isinstance(v, (int, str)) or isinstance(v, bool):
                    raise ApiError(400, f"{k} must be an amount")
                try:
                    v = v if isinstance(v, int) else parse_money(v)
                except (TypeError, ValueError) as e:
                    raise ApiError(400, f"{k}: {e}") from None
                if v is None or v < 0:
                    raise ApiError(400, f"{k} must be zero or more")
            if k == "llm":
                if not isinstance(v, dict) or v.get("provider") not in ("none", "ollama", "anthropic", "openai"):
                    raise ApiError(400, "llm.provider must be none|ollama|anthropic|openai")
                if any(x in v for x in ("api_key", "key", "secret")):
                    raise ApiError(400, "API keys belong in settings.env, not in the database")
                url = str(v.get("url") or "")
                if url and not re.match(r"^http://(localhost|127\.0\.0\.1)(:\d+)?$", url):
                    raise ApiError(400, "Ollama URL must be a local http://localhost:<port> address")
                v = {"provider": v["provider"], "model": (str(v.get("model") or "").strip() or None),
                     **({"url": url} if url else {})}
            clean[k] = v
        if clean:
            self._user_write(s, lambda: set_settings_atomic(s.repo, clean), "settings change")
        return self.get_settings(s, q, b)

    def _user_write(self, s, fn, what: str):
        """A user's save: retried with backoff while the database is busy, under the API write lock
        (held per attempt only). 503 with a clear "NOT saved" message if it never gets a turn."""
        try:
            return user_write(s.repo, fn, what=what, lock=self.write_lock)
        except WriteBusy as e:
            raise ApiError(503, str(e)) from None

    def import_sv(self, s, q, b):
        if not b:
            raise ApiError(400, "empty body")
        with self.write_lock:
            try:
                rep = import_export(s.repo, b)             # one transaction: rolled back if anything fails
            except Exception as e:  # noqa: BLE001 - nothing was stored; say why
                raise ApiError(400, f"import failed: {e}") from None
        from ..companion.importer import refresh_after_import
        from ..writer import after_commit
        # the rollups after the commit: on the post-commit job thread in the app (the save returns at once
        # and the write lock isn't held for them), inline otherwise
        after_commit("rollups after import", lambda r: refresh_after_import(r, rep, s if r is s.repo else None),
                     s.repo, raise_inline=True)
        from ..alerts import evaluate_soon
        evaluate_soon(s.repo.path, "addon import")      # your scan and auctions: deals and undercuts now
        return rep.__dict__

    def db_compact_status(self, s, q, b):
        """Database size, empty space, statistics and the last compact (Settings → Compact database)."""
        import shutil
        from ..maintenance import _has_stats, db_stats
        st = db_stats(s.repo)
        free = shutil.disk_usage(Path(s.repo.path).resolve().parent).free if s.repo.path != ":memory:" else None
        return {**st, "old_index": s.repo.observation_index_is_old(), "has_stats": _has_stats(s.repo),
                "analyzed_at": s.repo.get_setting("db.analyzed_at"),
                "need_free_mb": round(st["size_mb"] * 1.2), "disk_free_mb": free // 1_000_000 if free is not None else None,
                "requested": bool(s.repo.get_setting("db.compact_requested")),
                "workers_paused": WRITER.paused() == "compact",
                "result": s.repo.get_setting("db.compact_result")}

    def db_compact_start(self, s, q, b):
        with self.write_lock:
            s.repo.set_setting("db.compact_requested", True)
            s.repo.commit()
        if App.maintenance_worker is not None:
            App.maintenance_worker.trigger()
        return self.db_compact_status(s, q, b)

    def import_obs(self, s, q, b):
        fmt = q.get("format", "csv")
        if fmt not in ("csv", "json", "blizzard_api", "ahfyi"):
            raise ApiError(400, "format must be csv|json|blizzard_api|ahfyi")
        market = self.market(s, q, True)
        source = {"csv": "csv", "json": "json", "blizzard_api": "blizzard_api", "ahfyi": "ahfyi"}[fmt]
        with self.write_lock:
            try:
                res = IngestService(s.repo, self.clock).import_bytes(source, b, market_id=market,
                                                                     observed_at=_int(q, "observed_at"))
            except ValueError as e:
                raise ApiError(400, str(e)) from None
        ids = [res.batch_id] if res.batch_id else []
        if ids:
            from ..writer import after_commit
            after_commit(f"rollups of batch {ids[0]}", lambda r: (s if r is s.repo else Services(r, self.clock)).refresh_rollups(
                batch_ids=ids), s.repo, raise_inline=True)
        return {**res.__dict__, "rejections": [r.__dict__ for r in res.rejections[:200]]}

    backfill_worker = None
    everloot_worker = None
    hub_worker = None
    datafile_worker = None
    maintenance_worker = None
    _ai_briefings: dict = {}
    autowatcher = None
    update_checker = None
    guide_worker = None
    db_path = None
    last_request_at = 0.0          # time.time() of the last dashboard request (automatic updates wait for idle)

    remote = None

    def privacy_status(self, s, q, b):
        """What leaves this computer and the switches for it (GI-086; docs/PRIVACY.md)."""
        from ..privacy import CLOUD_LLM_DISCLOSURE, backups_with_names, cloud_llm_allowed, stored_names_count
        return {"cloud_llm_allowed": cloud_llm_allowed(s.repo),
                "cloud_llm_forced_off": os.environ.get("GOLDINTEL_NO_CLOUD_LLM") == "1",
                "disclosure": CLOUD_LLM_DISCLOSURE, "stored_player_names": stored_names_count(s.repo),
                "backups_with_names": backups_with_names(s.repo)}

    def privacy_purge_names(self, s, q, b):
        """Replace other players' names kept by older versions (auction mail) with keyed hashes (GB-109).
        {"purge_backups": true, "confirm": true} also deletes the backups made before now, which still hold
        the names."""
        from ..privacy import purge_counterparty_names
        d = _json(b) if b else {}
        purge_backups = bool(d.get("purge_backups"))
        if purge_backups and d.get("confirm") is not True:
            raise ApiError(400, "deleting backups needs confirm: true")
        n = self._user_write(s, lambda: purge_counterparty_names(s.repo, purge_backups=purge_backups),
                             "forget player names")
        return {**self.privacy_status(s, q, b), "purged": n, "backups_deleted": purge_backups}

    def remote_toggle(self, s, q, b):
        if App.remote is None:
            raise ApiError(409, "remote view isn't available in this mode")
        d = _json(b)
        try:
            with self.write_lock:
                if d.get("new_pin"):
                    return App.remote.new_pin(s.repo)
                return App.remote.enable(s.repo, bool(d.get("enabled")))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def briefing(self, s, q, b):
        out = s.briefing(self.market(s, q, True))
        if q.get("ai") != "1":
            return out
        from ..advisor.advisor import SYSTEM_PROMPT, render_amounts, tool_numbers
        from ..advisor.providers import provider_from_settings
        prov = provider_from_settings(s.repo)
        if prov is None:
            return {**out, "ai_note": "No AI model configured (Settings → AI model)."}
        key = (getattr(prov, "model", ""), json.dumps(out["facts"], sort_keys=True, default=str))
        hit = App._ai_briefings.get(key)
        if hit and time.monotonic() - hit[0] < 3600:        # same facts: same briefing (the model takes ~a minute)
            return {**out, **hit[1], "ai_cached": True}
        try:
            turn = prov.complete(SYSTEM_PROMPT, [{"role": "user", "content":
                "Write a short, friendly market briefing (4-6 bullet points) for a WoW: Forever gold maker from these facts "
                "only. Money values are copper.\n" + json.dumps(out["facts"], default=str)}], [])
            text, unverified = render_amounts(turn.text, tool_numbers([out["facts"]]))
            App._ai_briefings[key] = (time.monotonic(), {"ai_text": text, "ai_unverified": unverified})
            while len(App._ai_briefings) > 20:
                App._ai_briefings.pop(next(iter(App._ai_briefings)))
            return {**out, "ai_text": text, "ai_unverified": unverified}
        except Exception as e:  # noqa: BLE001 - the rule-based briefing is always there
            return {**out, "ai_note": f"AI model unavailable ({e}); showing the rule-based briefing."}

    def deals(self, s, q, b):
        rows = s.repo.query(f"SELECT * FROM deal_alert ORDER BY created_at DESC LIMIT {self.DEALS_SHOWN}")
        # every unseen deal, not just those in the newest 200 (the badge was capped by the window, GB-116)
        n = s.repo.one("SELECT COUNT(*) n FROM deal_alert WHERE seen_at IS NULL")["n"]
        return {"deals": rows, "unseen": n}

    DEALS_SHOWN = 200

    def deals_seen(self, s, q, b):
        """Mark seen the deals the Alerts page showed (`keys`), never older ones it didn't (GB-116 /
        APP-016). Without `keys` (an older page): the newest DEALS_SHOWN, which is what it showed."""
        d = _json(b) or {}
        keys = d.get("keys")
        if keys is not None and (not isinstance(keys, list) or not all(isinstance(k, str) for k in keys)):
            raise bad("keys", "keys must be a list of deal keys")
        with self.write_lock:
            if keys is None:
                s.repo.conn.execute(
                    "UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                    f"(SELECT alert_key FROM deal_alert ORDER BY created_at DESC LIMIT {self.DEALS_SHOWN})", (self.clock(),))
            else:
                for i in range(0, min(len(keys), 1000), 400):
                    part = keys[i:i + 400]
                    s.repo.conn.execute(f"UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                                        f"({','.join('?' * len(part))})", (self.clock(), *part))
            s.repo.commit()
        return {"ok": True}

    def save_alert_settings(self, s, q, b):
        from ..alerts import DEFAULTS, settings
        d = _json(b)
        cur = settings(s.repo)
        for k in ("enabled", "mac", "discord", "buy_signals", "vendor_flips", "price_alerts", "undercuts"):
            if k in d:
                cur[k] = as_bool(d[k], k)                 # bool("no") was True (GB-114)
        if "min_profit" in d:
            # 400 naming the field for "zz" (was a 500); "0" is a valid amount, not "use the default"
            v = as_money(d["min_profit"], "min_profit")
            cur["min_profit"] = DEFAULTS["min_profit"] if v is None else v
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"alerts": cur}), "alert settings")
        return cur

    def test_notify(self, s, q, b):
        from ..alerts import notify
        self._user_write(s, lambda: s.repo.conn.execute(          # GB-098: under the write lock, retried
            "INSERT OR REPLACE INTO deal_alert (alert_key, kind, title, detail, created_at) "
            "VALUES ('test','test','Test alert','Notifications from Gold Intel are working.',?)",
            (self.clock(),)), "test alert")
        sent = notify(s.repo, [{"alert_key": "test", "title": "Test alert",
                                "detail": "Notifications from Gold Intel are working."}])
        return {"sent": sent}

    def shopping(self, s, q, b):
        wants = []
        for part in (q.get("items") or "").split(","):
            rid, _, n = part.partition(":")
            if rid.isdigit() and n.isdigit() and 0 < int(n) <= 10000:
                wants.append((int(rid), int(n)))
        if not wants:
            raise ApiError(400, "items=recipeId:count,... is required")
        return s.shopping_list(self.market(s, q, True), wants[:50], character_id=_int(q, "character"),
                               craft_intermediates=q.get("craft", "1") != "0")

    def guide_check(self, s, q, b):
        try:
            return s.guide_check(self.market(s, q, False) if q.get("market") else s.default_market(), q.get("id", ""))
        except ValueError as e:
            raise ApiError(404, str(e)) from None

    def guide_state(self, s, q, b):
        d = _json(b)
        gph = as_money(d.get("user_gph"), "user_gph")          # "zz" was a 500 (GB-114)
        state = choice(d.get("state"), "state", ("new", "saved", "tried", "hidden"))
        status = choice(d.get("status"), "status", ("active", "caution", "exploit_banned", "nerfed", "unreviewed"))
        notes = as_str(d.get("notes"), "notes", max_len=100_000)
        try:
            with self.write_lock:
                return s.set_guide_state(str(d.get("guide_id", "")), state=state, notes=notes,
                                         user_gph=gph, status=status)
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def guide_link(self, s, q, b):
        d = _json(b)
        try:
            with self.write_lock:
                return s.add_guide_link(str(d.get("url", "")), d.get("title"), d.get("category"))
        except ValueError as e:
            raise ApiError(400, str(e)) from None

    def guide_follow(self, s, q, b):
        from ..guides.service import follow_channel
        from ..sources.http import HttpClient, HttpError
        d = _json(b)
        if "source_key" in d:                       # follow / unfollow an existing source
            with self.write_lock:
                s.repo.conn.execute("UPDATE guide_source SET follow=? WHERE source_key=?",
                                    (1 if d.get("follow") else 0, str(d["source_key"])))
                s.repo.commit()
            if d.get("follow") and App.guide_worker:
                App.guide_worker.trigger()
            return {"ok": True}
        try:       # the network lookup runs outside the write lock; only the INSERT takes it (GI-018)
            src = follow_channel(s.repo, HttpClient(timeout=20, retries=1), str(d.get("url", "")), lock=self.write_lock)
        except (ValueError, HttpError, OSError) as e:
            raise ApiError(400, f"couldn't follow that channel: {e}") from None
        if App.guide_worker:
            App.guide_worker.trigger()
        return src

    def guide_refresh(self, s, q, b):
        if App.guide_worker is None:
            raise ApiError(409, "guide feed is disabled (GOLDINTEL_GUIDES_FEED=0)")
        App.guide_worker.trigger()
        return {"ok": True}

    def save_secret(self, s, q, b):
        from .. import secrets_store
        d = _json(b)
        try:
            out = secrets_store.save(str(d.get("name", "")), d.get("value"))
        except ValueError as e:
            raise ApiError(400, str(e)) from None
        except RuntimeError as e:
            raise ApiError(500, str(e)) from None
        started = False
        if App.db_path and str(d.get("name", "")).startswith("BLIZZARD_"):
            started = start_background_sync(App.db_path) is not None
        return {"saved": out, "blizzard_sync_started": started}

    def get_post_rules(self, s, q, b):
        from .. import posting
        rules = posting.load(s.repo)
        names = s.names(list(rules["items"]))
        from ..market import durations
        return {"rules": rules, "classes": {str(k): v for k, v in posting.CLASSES.items()}, "defaults": posting.DEFAULT,
                "item_names": names, "durations": durations.table(s.repo)}

    def set_post_rules(self, s, q, b):
        from .. import posting
        try:
            rules = posting.validate(_json(b))
        except (ValueError, TypeError, AttributeError, OverflowError) as e:      # a list where an object goes (GB-114)
            raise ApiError(400, str(e)) from None
        with self.write_lock:
            s.repo.set_setting(posting.SETTING, rules)
            s.repo.commit()
        return {"ok": True, "rules": rules}

    def set_sniper(self, s, q, b):
        from .. import posting
        try:
            v = posting.sniper_validate(_json(b), self.clock())
        except (ValueError, TypeError, OverflowError) as e:                     # "inf" (GB-114)
            raise ApiError(400, str(e)) from None
        with self.write_lock:
            s.repo.set_setting(posting.SNIPER_SETTING, v)
            s.repo.commit()
        return {"ok": True, "settings": v}

    def add_event(self, s, q, b):
        import datetime
        from ..events import CATEGORIES
        d = _json(b)
        try:
            day = datetime.date.fromisoformat(str(d["date"])).toordinal() - datetime.date(1970, 1, 1).toordinal()
            name = str(d["name"]).strip()[:120]
            raw = d.get("categories") or ["raid_consumables", "consumable_mats"]
            if not isinstance(raw, list):
                raise ValueError("categories must be a list")
            cats = [c for c in raw if isinstance(c, str) and c in CATEGORIES]
            if not name or not cats:
                raise ValueError("a name and at least one category are needed")
            note = as_str(d.get("note") or None, "note", max_len=10_000)
        except (KeyError, ValueError, OverflowError) as e:
            raise ApiError(400, f"bad event: {e}") from None
        with self.write_lock:
            recurs = f"weekly:{datetime.date.fromisoformat(str(d['date'])).weekday()}" if d.get("weekly") else None
            s.repo.conn.execute("INSERT INTO content_event (name, day, categories, note, source, created_at, recurs) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (name, day, ",".join(cats), (note or "")[:300] or None, "you", self.clock(), recurs))
            s.repo.commit()
        return {"ok": True}

    def del_event(self, s, q, b, eid):
        with self.write_lock:
            s.repo.conn.execute("DELETE FROM content_event WHERE event_id=? AND key IS NULL", (int(eid),))
            s.repo.commit()
        return {"ok": True}

    def event_plan(self, s, q, b, eid):
        from ..events import plan
        try:
            rise = float(q.get("rise", 20)) / 100
            days = float(q.get("days", 7))
        except ValueError:
            raise ApiError(400, "rise and days must be numbers") from None
        try:
            m = self.market(s, q, True)
            out = plan(s, m, int(eid), max(0.0, min(rise, 5.0)), max(1.0, min(days, 30.0)))
            _buy_trust(s, (out or {}).get("items") or [], market_id=m, estimate=True)
            return out
        except KeyError:
            raise ApiError(404, "no such event") from None

    def app_update(self, s, q, b):
        from .. import appupdate as au
        cur = au.current_version()
        git = not cur and au.git_mode()
        off = bool(git and au.git_disabled())
        last = s.repo.get_setting("app_update") or {}
        if (cur or git) and not off and App.update_checker is not None \
                and now_ms() - int(last.get("checked_at") or 0) > au.STALE_AFTER_MS:
            App.update_checker.check_soon()      # answer now from the last check; the page asks again shortly
        out = {"enabled": bool(cur or git) and not off, "mode": "git" if git else ("windows" if cur else None), "current": cur}
        if off:                                  # GI-078: say why, instead of "enabled, auto"
            out.update({"disabled_reason": "setting", "disabled": "Updates are turned off on this computer (GOLDINTEL_GIT_UPDATES=0)."})
        if git:
            out.update(au.local_version())       # the version without waiting for a check
        if (cur or git) and not off:
            out.update({k: v for k, v in last.items() if k not in ("current", "addon_version")})   # the running ones are read locally
            if git and last.get("channel") and last.get("channel") != au.channel_setting(s.repo):
                out.update({"newer": False, "behind": 0, "notes": ""})    # checked on the other channel: wait for the re-check
        out["last_install"] = s.repo.get_setting("app_update_result")
        if git:
            a = au.auto_setting(s.repo)
            out.update({"auto": a["on"], "auto_notice": a["notice"], "auto_idle_min": au.IDLE_S // 60,
                        "channel": au.channel_setting(s.repo), "require_signed": au.require_signed(),
                        "install": dict(au.PROGRESS) or None, "checking": bool(App.update_checker and App.update_checker.busy())})
            res = au.last_result(App.db_path or s.repo.path)
            if res:
                out["last_result"] = res
        else:
            out["auto"] = False
        return out

    def app_update_check(self, s, q, b):
        from .. import appupdate as au
        if au.git_mode() and not au.current_version() and au.git_disabled():
            raise ApiError(409, "Updates are turned off on this computer (GOLDINTEL_GIT_UPDATES=0).")
        if App.update_checker is None:
            raise ApiError(409, "Updates aren't available for this copy (not a git checkout or the Windows app).")
        App.update_checker.run_once()            # one at a time: a second click waits for the running check
        return self.app_update(s, q, b)

    def app_update_install(self, s, q, b):
        import subprocess
        import sys
        from .. import appupdate as au
        info = self.app_update(s, q, b)
        if info.get("mode") == "git" and au.git_mode():
            if info.get("disabled_reason"):
                raise ApiError(409, info["disabled"])
            if not info.get("newer"):
                raise ApiError(409, "There's no update to install.")
            if au.INSTALL_LOCK.locked():
                raise ApiError(409, "An update is already being installed.")
            db = App.db_path or s.repo.path
            threading.Thread(target=_git_update_thread, args=(db, info.get("target")), name="goldintel-update",
                             daemon=True).start()
            return {"ok": True, "installing": True, "steps": ["backing_up", "downloading", "testing", "restarting"]}
        if not info.get("enabled") or not getattr(sys, "frozen", False):
            raise ApiError(409, "App updates apply to the installed Windows version.")
        if not info.get("newer"):
            raise ApiError(409, "You already have the latest version.")
        # The launcher downloads and verifies the installer, then runs it; the installer stops this
        # service, replaces the program and reopens Gold Intel.
        subprocess.Popen([sys.executable, "--update"], creationflags=0x00000008 | 0x08000000,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return {"ok": True, "installing": info.get("latest")}

    def app_update_channel(self, s, q, b):
        from .. import appupdate as au
        ch = (_json(b) or {}).get("channel")
        if ch not in au.CHANNELS:
            raise ApiError(400, "channel must be release or branch")
        s.repo.set_setting("app_update_channel", ch)
        s.repo.commit()
        if App.update_checker is not None:
            App.update_checker.check_soon()
        return self.app_update(s, q, b)

    # ── Settings -> Backups (GI-020) ─────────────────────────────────────
    def backups(self, s, q, b):
        from .. import backup
        return backup.status(App.db_path or s.repo.path, s.repo)

    def backups_create(self, s, q, b):
        from .. import backup
        db = App.db_path or s.repo.path
        if not backup.create_in_background(db, "manual", backup.keep_count(s.repo)):
            raise ApiError(409, "A backup is already being written.")
        return {**backup.status(db, s.repo), "busy": True}

    def backups_keep(self, s, q, b):
        from .. import backup
        try:
            n = int((_json(b) or {}).get("keep"))
        except (TypeError, ValueError):
            raise ApiError(400, "keep must be a number from 1 to 50") from None
        if not 1 <= n <= 50:
            raise ApiError(400, "keep must be a number from 1 to 50")
        s.repo.set_setting("backup.keep", n)
        s.repo.commit()
        return backup.status(App.db_path or s.repo.path, s.repo)

    def backups_restore(self, s, q, b):
        """Restore needs every connection closed: note the request and restart; the next start
        restores before opening the database (the current file is kept, renamed)."""
        from .. import appupdate, backup
        db = App.db_path or s.repo.path
        try:
            r = backup.request_restore(db, str((_json(b) or {}).get("name") or ""))
        except ValueError as e:
            raise ApiError(404, str(e)) from None
        if getattr(__import__("sys"), "frozen", False):
            return {**r, "restart": "manual", "message": "Quit Gold Intel and open it again to finish restoring."}
        log.warning("restore of %s requested; restarting", r["name"])
        appupdate.restart_in_place()
        return {**r, "restart": "now"}

    _timings: list = []
    BOOT = f"{os.getpid()}-{int(time.time())}"

    @classmethod
    def note_timing(cls, method: str, path: str, secs: float, size: int) -> None:
        """Slow requests (over 1 s), newest last, for Settings > Speed and the log."""
        cls.last_request_at = time.time()          # automatic updates wait until the dashboard is idle
        if secs < 1.0:
            return
        log.warning("slow request: %s %s took %.1fs (%d KB)", method, path, secs, size // 1024)
        cls._timings.append({"at": now_ms(), "path": path, "seconds": round(secs, 2), "kb": size // 1024})
        del cls._timings[:-40]

    def profile(self, s, q, b):
        """Diagnostics: build one page fresh (no cache) under the profiler and say where the time went,
        including time spent waiting for the database. /api/profile?path=/api/overview&market=..."""
        import cProfile
        import pstats
        path = q.get("path") or ""
        if not path.startswith("/api/") or path.startswith("/api/profile"):
            raise ApiError(400, "path must be a dashboard page such as /api/overview")
        query = {k: v for k, v in q.items() if k not in ("path", "top")}
        target = None
        for m, pat, fn in self.routes:
            mt = pat.match(path) if m == "GET" else None
            if mt:
                target = (fn, mt.groupdict())
                break
        if target is None:
            raise ApiError(404, "no such page")
        busy = s.repo.conn.execute("PRAGMA busy_timeout").fetchone()[0]
        pr = cProfile.Profile()
        t0 = time.monotonic()
        pr.enable()
        err = None
        try:
            target[0](s, query, b"", **target[1])
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
        pr.disable()
        wall = time.monotonic() - t0
        st = pstats.Stats(pr)
        rows = []
        for (fname, line, func), (cc, nc, tt, ct, _) in st.stats.items():
            short = fname.split("goldintel/")[-1] if "goldintel/" in fname else fname.rsplit("/", 1)[-1]
            rows.append({"fn": f"{short}:{line} {func}", "calls": nc, "own_s": round(tt, 3), "total_s": round(ct, 3)})
        top = _int(q, "top", 40) or 40
        by_total = sorted((r for r in rows if "goldintel" in r["fn"] or "/" in r["fn"] or r["fn"].startswith(("services", "market", "crafting", "flipping"))),
                          key=lambda r: -r["total_s"])[:top]
        by_own = sorted(rows, key=lambda r: -r["own_s"])[:20]
        sql = [r for r in rows if "sqlite3" in r["fn"] or "execute" in r["fn"] or "fetch" in r["fn"]]
        return {"path": path, "query": query, "wall_s": round(wall, 2), "error": err, "busy_timeout_ms": busy,
                "sql_s": round(sum(r["own_s"] for r in sql), 2), "by_total": by_total, "by_own": by_own}

    def perf(self, s, q, b):
        jobs = {k: s.repo.get_setting(k) for k in ("addon_data", "ahfyi_backfill")}
        return {"slow": list(reversed(App._timings)),
                "jobs": {"in_game_file_seconds": (jobs["addon_data"] or {}).get("seconds"),
                         "in_game_file_where": (jobs["addon_data"] or {}).get("where"),
                         "backfill": (jobs["ahfyi_backfill"] or {}).get("state")},
                "threads": sorted(t.name for t in threading.enumerate() if t.name.startswith("goldintel"))}

    def app_update_auto(self, s, q, b):
        from ..appupdate import set_auto
        on = bool((_json(b) or {}).get("on"))
        set_auto(s.repo, on)                         # an explicit choice (GI-007: off unless chosen)
        s.repo.commit()
        return self.app_update(s, q, b)

    def app_update_seen(self, s, q, b):
        r = s.repo.get_setting("app_update_result")
        if r:
            s.repo.set_setting("app_update_result", {**r, "seen": True})
        return {"ok": True}

    def autowatch_retry(self, s, q, b):
        if App.autowatcher is None:
            raise ApiError(409, "Automatic import isn't running (the app was started without --watch).")
        rep = App.autowatcher.retry()
        return {"autowatch": s.repo.get_setting("autowatch"), "imported": rep is not None}

    def addon_data_now(self, s, q, b):
        if App.datafile_worker is None:
            raise ApiError(409, "The in-game data file is turned off (GOLDINTEL_ADDON_DATA=0).")
        return App.datafile_worker.run_once(force=True)

    def save_cart(self, s, q, b):
        """The Neutral/Faction buying cart. send=true also writes the in-game data file now.
        Deletes only lines the page saw (seen) and left out, or named in remove (GB-004, decision 2:
        companion/cartsync.py); lines it can't store are reported in `dropped`, never dropped silently."""
        from ..companion import cartsync
        b = _json(b) or {}
        items, dropped = [], []
        raw = b.get("items") if isinstance(b.get("items"), list) else []
        for w in raw[:cartsync_limit()]:
            k = str(w.get("k") or "")[:24] if isinstance(w, dict) else ""
            name = str(w.get("name") or "")[:80] if isinstance(w, dict) else ""
            try:
                it = {"id": int(w["id"]), "q": max(1, min(10_000, int(w["q"]))), "max": max(1, int(w["max"])),
                      "from": str(w["from"]), "to": str(w.get("to") or ""), "sell": max(0, int(w.get("sell") or 0)),
                      "name": name, "k": k,
                      "group": str(w.get("group") or "cross"), "why": str(w.get("why") or "")[:60]}
                it.update(cart_extra(w))
            except (KeyError, TypeError, ValueError, OverflowError):
                dropped.append({"k": k, "name": name, "why": "the item id, quantity or price isn't a number"})
                continue
            if it["id"] <= 0:
                dropped.append({"k": k, "name": name, "why": "no item id"})
                continue
            if (it["group"] not in CART_GROUPS or not it["k"] or it["from"] not in CART_HOUSES + ("vendor",)
                    or it["to"] not in CART_HOUSES + ("vendor", "")
                    or (it["group"] == "cross" and (it["from"] == it["to"] or it["to"] not in CART_HOUSES))):
                dropped.append({"k": k, "name": name, "why": "the group or the houses to buy and sell at aren't valid"})
                continue
            items.append(it)
        proto = cartsync.parse_protocol(b)
        from ..cartcheck import fill_prices
        prev0 = {c.get("k"): c for c in s.repo.get_setting("cart") or []}
        mk = b.get("market") if isinstance(b.get("market"), str) and s.repo.get_market(b["market"]) else None
        fill_prices(s, items, prev0, mk, s.clock())
        res: dict = {}

        def write() -> None:
            # read the cart inside the write turn: an import may have changed it since (INT-001)
            prev_list = s.repo.get_setting("cart") or []
            prev = {c.get("k"): c for c in prev_list}
            rev = cartsync.current_rev(s.repo)
            m = cartsync.merge(prev_list, items, proto, rev, CART_MAX)
            res.clear()
            res.update(m, stale=proto["base_rev"] is not None and proto["base_rev"] != rev)
            if not m["changed"]:
                return
            vals = {"cart": m["cart"], cartsync.REV_SETTING: m["rev"]}
            from ..companion.importer import CART_DONE_SETTING, trim_cart_done
            gone = set(m["deleted"]) - {None, ""}
            if gone:               # deleted here: an in-game copy not heard back about can't re-add it (GI-068)
                done = dict(s.repo.get_setting(CART_DONE_SETTING) or {})
                done.update({k: s.clock() for k in gone})
                vals[CART_DONE_SETTING] = trim_cart_done(done)
            checks = s.repo.get_setting("cart.check") or {}
            if checks:     # a line that changed price or left the cart loses its old check
                keep = {it["k"] for it in m["cart"] if (prev.get(it["k"]) or {}).get("price") == it.get("price")}
                vals["cart.check"] = {k: v for k, v in checks.items() if k in keep}
            set_settings_atomic(s.repo, vals)
        self._user_write(s, write, "cart")       # retried while the database is busy, never silently lost
        for k in res.get("full", []):
            it = next((x for x in items if x["k"] == k), {})
            dropped.append({"k": k, "name": it.get("name", ""), "why": f"the cart is full ({CART_MAX} lines)"})
        for k in res.get("gone_elsewhere", []):
            it = next((x for x in items if x["k"] == k), {})
            dropped.append({"k": k, "name": it.get("name", ""), "why": "removed meanwhile (another page or the game)"})
        if dropped:
            log.info("cart save: %d line(s) not stored: %s", len(dropped),
                     "; ".join(f"{d['k'] or '?'} ({d['why']})" for d in dropped[:5]))
        stored = {c.get("k") for c in (s.repo.get_setting("cart") or [])}
        out = {"saved": sum(1 for it in items if it["k"] in stored), "sending": False, "dropped": dropped,
               "stale": bool(res.get("stale")), "deleted": res.get("deleted", [])}
        view = cart_view(s.repo)
        if App.datafile_worker:
            if b.get("send"):
                App.datafile_worker.write_soon()          # the page polls /api/addon-data for the result
                out["sending"] = True
            elif res.get("changed"):
                App.datafile_worker.trigger()
        else:
            view["addon_data"] = {"state": "disabled"}
        return {**view, **out}

    def characters_worth(self, s, q, b):
        """Characters with named, valued inventory and net worth (gold + stock), per character and account."""
        from ..worth import add_worth
        chars = s.characters()
        m = q.get("market")
        mk = m if m and s.repo.get_market(m) else s.default_market()
        return {"characters": chars, "account": add_worth(s, chars, mk)}

    def recheck_cart(self, s, q, b):
        """Re-price the cart from the latest data; flags lines that moved, went over the limit or are stale."""
        from ..cartcheck import DEFAULT_THRESHOLD, STALE_H, recheck
        b = _json(b) or {}
        try:
            th = float(b.get("threshold") if b.get("threshold") not in (None, "") else DEFAULT_THRESHOLD)
            stale_h = float(b.get("stale_h") if b.get("stale_h") not in (None, "") else STALE_H)
        except (TypeError, ValueError):
            raise ApiError(400, "threshold and stale_h must be numbers") from None
        if not (0 < th <= 5) or not (0 < stale_h <= 24 * 30):
            raise ApiError(400, "threshold must be between 0 and 5 (e.g. 0.1 = 10%); stale_h between 0 and 720")
        mk = b.get("market") if isinstance(b.get("market"), str) and s.repo.get_market(b["market"]) else None
        items = s.repo.get_setting("cart") or []
        res = recheck(s, items, market_hint=mk, now=s.clock(), threshold=th, stale_h=stale_h)
        self._user_write(s, lambda: set_settings_atomic(s.repo, {"cart.check": res}), "cart re-check")   # GB-098/GAP-010
        view = cart_view(s.repo)
        view["recheck"] = {"at": s.clock(), "threshold": th, "stale_h": stale_h, "lines": len(res),
                           "flagged": sum(1 for r in res.values() if set(r["flags"]) - {"vendor"})}
        return view

    def saved_shopping_list(self, s, q, b):
        """The Shopping List page's saved recipes (what the in-game AH panel shows): the page loads these
        instead of overwriting them with one browser's localStorage (GB-018). Not page-cached."""
        items = [{"rid": int(w["rid"]), "n": int(w["n"])} for w in (s.repo.get_setting("shopping.list") or [])
                 if isinstance(w, dict) and _int(w, "rid") and _int(w, "n")]
        craft = s.repo.get_setting("shopping.craft")
        return {"items": items, "craft": True if craft is None else bool(craft)}

    def save_shopping_list(self, s, q, b):
        """The Shopping List page's recipes, kept here too so the in-game AH panel can show them."""
        b = _json(b) or {}
        raw = b.get("items") if isinstance(b.get("items"), list) else []
        items = [{"rid": int(w["rid"]), "n": max(1, min(10_000, int(w["n"])))} for w in raw
                 if isinstance(w, dict) and all(str(w.get(k, "")).isascii() and str(w.get(k, "")).isdigit()
                                                and len(str(w.get(k, ""))) <= 12 for k in ("rid", "n"))][:200]
        self._user_write(s, lambda: set_settings_atomic(
            s.repo, {"shopping.list": items, "shopping.craft": bool(b.get("craft", True))}), "shopping list")
        if App.datafile_worker:
            App.datafile_worker.trigger()
        return {"saved": len(items)}

    def inventory_health(self, s, q, b):
        from ..inventory_health import inventory_health
        days = _int(q, "days") or 90
        if not 1 <= days <= 365:
            raise ApiError(400, "days must be 1-365")
        return inventory_health(s, self.market(s, q, False), days)

    def hub_status(self, s, q, b):
        from ..sources.hub import DEFAULT_REPO, hub_settings
        return {**hub_settings(s.repo), "last": s.repo.get_setting("hub.last"), "default_repo": DEFAULT_REPO,
                "all_houses": bool(s.repo.get_setting("hub.all_houses", False)),
                "running": App.hub_worker is not None,
                "local_keys": bool(os.environ.get("BLIZZARD_CLIENT_ID") and os.environ.get("BLIZZARD_CLIENT_SECRET"))}

    def hub_update(self, s, q, b):
        from ..sources.hub import DEFAULT_REPO, canonical_spec, hub_settings
        b = _json(b) or {}
        if "repo" in b or "enabled" in b:
            if hub_settings(s.repo)["from_env"]:
                raise ApiError(409, "The data repo is set by GOLDINTEL_HUB in settings.env; change it there.")
            spec = str(b.get("repo", s.repo.get_setting("hub.repo", "")) or "").strip()
            if b.get("enabled") is False or not spec:
                s.repo.set_setting("hub.repo", "off")
            else:
                try:
                    spec = canonical_spec(spec)          # GitHub raw only (sources/hub.py base_url)
                except ValueError as e:
                    raise ApiError(400, str(e)) from None
                # every price, name and recipe comes from this repo: a new one needs an explicit yes
                # from the Settings card (the default, or the one already in use, doesn't)
                cur = str(s.repo.get_setting("hub.repo", DEFAULT_REPO) or "")
                if spec not in (cur, DEFAULT_REPO) and b.get("confirm") is not True:
                    raise ApiError(409, f"Confirm the change: Gold Intel would import prices, item names and recipes from {spec}. "
                                        "Use only a data repo you trust.")
                self._user_write(s, lambda: set_settings_atomic(       # GB-098: the three together or none
                    s.repo, {"hub.repo": spec, "hub.imported": [], "hub.items_sha": None}), "data repo")
            s.repo.commit()
        if "all_houses" in b:              # import houses you don't trade on too (sources/hub.py HouseFilter)
            self._user_write(s, lambda: set_settings_atomic(s.repo, {"hub.all_houses": bool(b["all_houses"])}),
                             "data repo houses")
        result = None
        if b.get("sync_now") and App.hub_worker is not None:
            result = App.hub_worker.run_now()
        return {**self.hub_status(s, q, None), "result": result}

    def own_sync_status(self, s, q, b):
        return {**s.own_sync_status(), "sync_running": _sync_thread is not None}

    def own_sync_update(self, s, q, b):
        from ..sources.own_sync import SETTING
        d = _json(b) or {}
        if "enabled" in d:
            s.repo.set_setting(SETTING, as_bool(d["enabled"], "enabled"))     # bool("no") was True (APP-009)
            s.repo.commit()
        started = False
        if d.get("run_now") and App.db_path:
            started = _start_own_sync_now(App.db_path)      # GB-120: one at a time, however often you click
        return {**self.own_sync_status(s, q, None), "started": started,
                **({"already_running": True} if d.get("run_now") and not started else {})}

    def trigger_everloot(self, s, q, b):
        if App.everloot_worker is None:
            raise ApiError(409, "Everloot sync is disabled (GOLDINTEL_EVERLOOT=0)")
        App.everloot_worker.trigger()
        return {"ok": True, "sync": s.repo.get_setting("everloot_sync")}

    def trigger_backfill(self, s, q, b):
        if App.backfill_worker is None:
            raise ApiError(409, "history backfill is disabled (GOLDINTEL_AHFYI_BACKFILL=0)")
        App.backfill_worker.trigger()
        return {"ok": True, "status": s.repo.get_setting("ahfyi_backfill")}

    def chat(self, s, q, b):
        d = _json(b)
        prof = d.get("profile", "balanced")
        if not isinstance(prof, str) or prof not in PROFILES:
            raise ApiError(400, "unknown profile")
        try:
            prov = provider_from_settings(s.repo)
        except RuntimeError as e:
            raise ApiError(400, f"AI model not configured: {e}") from None
        # No write lock around the model call (GI-018): the advisor takes it only for its INSERTs.
        try:
            return Advisor(s, prov, write_lock=self.write_lock).ask(
                str(d.get("message", "")), conversation_id=d.get("conversation_id"),
                character_id=_int(d, "character_id"), market_id=d.get("market_id"), profile=prof)
        except WriteBusy as e:
            raise ApiError(503, str(e)) from None
        except ValueError as e:
            raise ApiError(400, str(e)) from None


CART_MAX = 100
CART_HOUSES = ("neutral", "alliance", "horde")
CART_GROUPS = ("cross", "flip", "swing", "event", "craft", "shuffle", "disenchant", "vendor", "vendor_ah", "item", "upgrade")


def cart_view(repo) -> dict:
    """The cart with what the addon reports bought so far (from your last save)."""
    bought = repo.get_setting("cart.bought") or {}
    from ..cartcheck import profit_of
    checks = repo.get_setting("cart.check") or {}
    items = [{"group": "cross", "why": "", **it, "bought": min(it["q"], int(bought.get(it["k"]) or 0))}
             for it in (repo.get_setting("cart") or [])]
    for it in items:
        it["profit_unit"], it["profit_basis"] = profit_of(it)
        if it["k"] in checks:
            it["check"] = checks[it["k"]]
    from ..companion.cartsync import current_rev
    return {"items": items, "addon_data": repo.get_setting("addon_data"), "rev": current_rev(repo)}


def cartsync_limit() -> int:
    """How many posted lines are read: the cap plus room for lines the page sends that the app drops."""
    return CART_MAX * 2


def cart_extra(w: dict) -> dict:
    from ..cartcheck import clean_extra
    return clean_extra(w)


def git_update_now(repo, db_path: str | None = None, target: str | None = None, *, auto: bool = False) -> dict:
    """Backup, fast-forward to the release (or branch), self-test the new code, update the addon,
    note the result and restart with the new code (appupdate.safe_update; GI-007). Raises
    RuntimeError with a message for the user when it stops; the running version is then unchanged."""
    from ..appupdate import restart_in_place, safe_update
    try:
        r = safe_update(db_path or App.db_path or repo.path, target, auto=auto)
    except RuntimeError as e:
        raise RuntimeError("Couldn't update: " + str(e)) from None
    repo.set_setting("app_update_result", {**r, "at": now_ms(), "seen": False})
    repo.set_setting("app_update", {**(repo.get_setting("app_update") or {}), "newer": False, "behind": 0, "current": r["to"]})
    repo.commit()
    log.info("updated %s -> %s; restarting", r["from"], r["to"])
    restart_in_place()
    return r


def _git_update_thread(db_path: str, target: str | None) -> None:
    repo = SQLiteRepository(db_path)
    try:
        git_update_now(repo, db_path, target)
    except RuntimeError as e:
        log.warning("update: %s", e)
    except Exception:  # noqa: BLE001 - shown in Settings via appupdate.PROGRESS
        log.error("update failed\n%s", traceback.format_exc(limit=5))
    finally:
        repo.close()


def _json(b: bytes) -> dict:
    try:
        d = json.loads(b.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "invalid JSON") from None
    if not isinstance(d, dict):
        raise ApiError(400, "expected a JSON object")
    return d


def _approx_size(o, _depth: int = 0) -> int:
    """Rough JSON size of a response (bytes), sampling long lists: for the cache's byte budget."""
    from ..memsize import approx_size
    return approx_size(o)


class AppServer(ThreadingHTTPServer):
    """Closes each request thread's database connection when the request is done (GI-051), and counts
    the requests being answered (a graceful stop waits for them: shutdown.py, GI-106)."""
    app: "App | None" = None
    daemon_threads = True
    active = 0
    _active_lock = threading.Lock()

    def process_request_thread(self, request, client_address):  # noqa: D401
        with self._active_lock:
            self.active += 1
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._active_lock:
                self.active -= 1
            if self.app is not None:
                self.app.release_thread()

    def handle_error(self, request, client_address):  # noqa: D401
        """socketserver prints raw tracebacks (home folder, user name) to stderr = console.log (GB-103).
        A client that went away is not an error; anything else goes through the redacting log."""
        handle_request_error(client_address)


def handle_request_error(client_address) -> None:
    e = sys.exc_info()[1]
    if isinstance(e, (ConnectionError, TimeoutError)):
        log.info("client gone: %s", type(e).__name__)
        return
    log.error("request failed\n%s", traceback.format_exc(limit=8))     # redacted by logsetup's formatter


def make_handler(app: App, token: str | None, local_only: bool = True, auth="auto"):
    """The HTTP handler class. `auth`: the local sign-in check (api/localauth.py, GB-042). "auto" turns it
    on for a local server without an API token (the per-install secret beside app.db_path); None turns it
    off (the remote LAN view has its own pairing cookie)."""
    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
    from . import localauth
    if auth == "auto":
        auth = localauth.LocalAuth.for_db(getattr(app, "db_path", None)) if (local_only and not token) else None

    class Handler(BaseHTTPRequestHandler):
        server_version = server_header()          # from the addon TOC (GI-083)
        timeout = HANDLER_TIMEOUT_S           # socket timeout: a stalled client can't hold a thread forever

        def log_message(self, fmt, *args):  # path only; never headers/bodies
            log.info("%s %s", self.command, urllib.parse.urlsplit(self.path).path)

        def _send(self, status: int, body: bytes, ctype: str = "application/json", headers: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in httpguard.SECURITY_HEADERS:     # nosniff, CSP (+ frame-ancestors), X-Frame-Options
                self.send_header(k, v)
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _port(self) -> int | None:
            try:
                addr: Any = getattr(self.server, "server_address", ())
                return int(addr[1])
            except (AttributeError, IndexError, TypeError, ValueError):
                return None

        def _authorised(self) -> bool:
            if token:
                return httpguard.same_bytes(self.headers.get("Authorization") or "", f"Bearer {token}")
            if auth is not None:                       # local sign-in: cookie or the install's secret
                return auth.authorised(self.headers, self._port())
            return True

        def _bearer_client(self) -> bool:
            """Clients that authenticate with a header a browser never adds by itself (hosted token, or the
            local secret: CLI, watch --remote, scripts): no page token needed."""
            return bool(token) or (auth is not None and auth.bearer_ok(self.headers))

        def _login(self, query: str) -> None:
            """GET /auth/login?t=<one-time ticket>: sets the session cookie and goes to the dashboard."""
            if not httpguard.host_ok(self.headers, local_only):
                return self._send(403, b"refused", "text/plain")
            ok = auth.redeem(localauth.ticket_from_query(query))
            if ok or auth.cookie_ok(self.headers, self._port()):      # an old link in a restored tab
                hdr = {"Location": localauth.next_location(query), "Cache-Control": "no-store",
                       "Referrer-Policy": "no-referrer"}
                if ok:
                    hdr["Set-Cookie"] = auth.set_cookie(self._port())
                return self._send(303, b"", "text/plain", headers=hdr)
            return self._send(403, localauth.LOGIN_FAILED_PAGE.encode(), "text/html; charset=utf-8",
                              headers={"Cache-Control": "no-store"})

        def _same_site(self, method: str = "GET") -> bool:
            """Refuse requests a web page on another site makes to this local server (CSRF), and
            DNS-rebinding requests that reach 127.0.0.1 under a foreign host name (api/httpguard.py)."""
            return httpguard.host_ok(self.headers, local_only) and httpguard.origin_refusal(method, self.headers) is None

        def handle(self):  # one slot per connection: a flood can't start unlimited handler threads
            if not slots.acquire(timeout=5):
                try:
                    self.connection.sendall(b"HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except OSError:
                    pass
                return
            try:
                super().handle()
            except (TimeoutError, ConnectionError):      # the client went away mid-answer: not an error
                pass
            except Exception:  # noqa: BLE001 - logged redacted, never printed raw to console.log (GB-103)
                handle_request_error(self.client_address)
            finally:
                slots.release()

        def _handle(self, method: str) -> None:
            u = urllib.parse.urlsplit(self.path)
            # One decoded path for every check below AND for routing (GB-041): checking the raw path
            # while routing the unquoted one let /api/%70rofile skip the page-token rule.
            path = httpguard.request_path(u.path)
            if path is None:
                return self._send(400, b'{"error":"bad path"}')
            if path == "/healthz":                      # for the host's health check; reveals nothing
                try:
                    return self._send(200, b'{"ok":true}')
                except (TimeoutError, ConnectionError):  # the prober gave up already (APP-008)
                    return None
            if path == localauth.LOGIN_PATH and method == "GET" and auth is not None:
                return self._login(u.query)
            if not path.startswith("/api/"):
                return self._static(path)
            t0 = time.monotonic()
            try:
                if not self._authorised():
                    return self._send(401, json.dumps(localauth.UNAUTHORISED if auth is not None and not token
                                                      else {"error": "unauthorised"}).encode())
                if not self._same_site(method):
                    return self._send(403, b'{"error":"cross-site request refused"}')
                if path == "/api/csrf" and method == "GET":      # the dashboard's per-boot write token
                    return self._send(200, json.dumps({"token": httpguard.CSRF_TOKEN, "header": httpguard.CSRF_HEADER}).encode(),
                                      headers={"Cache-Control": "no-store"})
                q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
                # Bearer clients (hosted token, or the local secret: CLI, `watch --remote`) are exempt:
                # browsers never send that header cross-site on their own.
                if not self._bearer_client() and (method != "GET" or httpguard.sensitive_get(path, q)):
                    if method != "GET" and not httpguard.content_type_ok(path, self.headers):
                        return self._send(403, json.dumps({"error": "refused: send Content-Type: application/json"
                                                           + (" or application/octet-stream" if path in httpguard.RAW_BODY_ROUTES else ""),
                                                           "code": "content_type"}).encode())
                    if not httpguard.csrf_ok(self.headers):
                        return self._send(403, json.dumps({"error": "refused: missing or expired page token; reload the page",
                                                           "code": "csrf"}).encode())
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    return self._send(411, b'{"error":"send a Content-Length"}')
                try:
                    n = httpguard.body_length(self.headers, path, MAX_BODY)
                except OverflowError:
                    return self._send(413, b'{"error":"body too large"}')
                except ValueError:
                    return self._send(400, b'{"error":"bad Content-Length"}')
                body = self.rfile.read(n) if n else b""
                if len(body) < n:
                    return self._send(400, b'{"error":"incomplete body"}')
                try:
                    seen_at = float(self.headers.get("X-GI-Seen") or "") / 1000
                except ValueError:
                    seen_at = None
                loc = getattr(app, "local", None)
                if loc is not None:
                    loc.built_at = None
                out = app.dispatch(method, path, q, body, seen_at=seen_at)
                data = json.dumps(out, default=str).encode()
                built = getattr(loc, "built_at", None)           # a cached page: when it was built (GB-039)
                self._send(200, data, headers={"X-GI-Built-At": str(int(built * 1000))} if built else None)
                App.note_timing(method, path, time.monotonic() - t0, len(data))
            except ApiError as e:
                self._send(e.status, json.dumps({"error": str(e), **({"field": e.field} if e.field else {})}).encode())
            except (TimeoutError, ConnectionError):        # slow or vanished client (handler timeout)
                log.info("client gone on %s %s", method, path)
            except Exception:  # noqa: BLE001
                log.error("unhandled error on %s %s\n%s", method, path, traceback.format_exc(limit=5))
                if not local_only:                     # hosted / remote view: no internals to strangers
                    return self._send(500, b'{"error":"internal error (details in the server log)"}')
                e = sys.exc_info()[1]          # local app: say what broke, so a screenshot is enough to fix it
                where = traceback.extract_tb(e.__traceback__)[-1] if e and e.__traceback__ else None
                detail = f"{type(e).__name__}: {str(e)[:160]}" + (f" ({Path(where.filename).name}:{where.lineno})" if where else "")
                self._send(500, json.dumps({"error": f"internal error: {detail} (full details in the server log)"}).encode())

        def _static(self, path: str) -> None:
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve() or not target.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            self._send(200, target.read_bytes(), ctype)

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

    return Handler


MIN_TOKEN_LEN = 24


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8765, watch: bool = False) -> ThreadingHTTPServer:
    os.environ["GOLDINTEL_PORT"] = str(port)          # the in-game data file links back here
    token = os.environ.get("GOLDINTEL_API_TOKEN")
    if host not in ("127.0.0.1", "localhost", "::1"):
        if not token:
            raise SystemExit("Refusing to bind to a non-local address without GOLDINTEL_API_TOKEN set.")
        if len(token) < MIN_TOKEN_LEN:
            raise SystemExit(f"GOLDINTEL_API_TOKEN must be at least {MIN_TOKEN_LEN} characters for a public bind.")
    app = App(db_path)
    srv = AppServer((host, port), make_handler(app, token, local_only=host in ("127.0.0.1", "localhost", "::1")))
    srv.app = app
    from ..filemodes import fix_backup_modes
    fix_backup_modes(db_path)                      # backups made by older versions were 0644 (GB-104)
    from ..sources import catalog_fetch

    def _recipes_arrived() -> None:
        App._cache_epoch += 1                      # the planner page shows the new recipe database
    catalog_fetch.ON_DONE.append(_recipes_arrived)
    if host in ("127.0.0.1", "localhost", "::1"):
        from .remote import RemoteControl
        App.remote = RemoteControl(app, make_handler)
        App.remote.apply(app.services().repo)
    App.db_path = db_path
    start_background_sync(db_path)
    from ..sources.backfill import BackfillWorker, enabled as backfill_enabled
    if backfill_enabled():
        App.backfill_worker = BackfillWorker(db_path)
        App.backfill_worker.start()
    from ..maintenance import MaintenanceWorker
    from ..db.repository import start_lock_watchdog
    if worker_enabled("GOLDINTEL_LOCK_WATCHDOG"):
        start_lock_watchdog(log)
    from .. import services as _services
    _services.MEMO_ENABLED[0] = True
    if worker_enabled("GOLDINTEL_POSTCOMMIT"):
        # rollups, calibration and house matching after an import run here, not on the import's thread
        def _results_changed(_name: str) -> None:
            App._cache_epoch += 1
            _services.bump_settings_epoch()
        JOBS.on_done.append(_results_changed)
        JOBS.start(db_path)
    if worker_enabled("GOLDINTEL_INDEX_BUILD"):
        threading.Thread(target=_batch_ref_index, args=(db_path,), name="goldintel-obsindex", daemon=True).start()
    if worker_enabled("GOLDINTEL_REKEY_VARIANTS"):
        threading.Thread(target=_rekey_variants, args=(db_path,), name="goldintel-rekey", daemon=True).start()
    if worker_enabled("GOLDINTEL_MAINTENANCE"):
        App.maintenance_worker = MaintenanceWorker(db_path)
        App.maintenance_worker.start()
    if worker_enabled("GOLDINTEL_BACKFILLS"):
        threading.Thread(target=_demand_backfill, args=(db_path,), name="goldintel-demand", daemon=True).start()
    from .. import appupdate as _au
    from ..appupdate import CHECK_EVERY_S
    if worker_enabled("GOLDINTEL_UPDATE_CHECK") and (
            _au.current_version() or (_au.git_mode() and not _au.git_disabled())):   # Windows build, or a git checkout (Mac)
        upd = supervisor.register("appupdate")

        def save(r, _db=db_path):
            # Called on the update checker's thread: an exception here would end that thread for good
            # (GI-012), so failures are recorded and the next scheduled check tries again.
            upd.run(_save, r, _db)
            upd.wait_s(CHECK_EVERY_S)

        def _save(r, _db):
            repo = SQLiteRepository(_db)
            try:
                repo.set_setting("app_update", {**r, "checked_at": now_ms()})
                repo.commit()
                # Mac: install by itself only if you turned that on, only while the dashboard is idle,
                # and never over files edited by hand (GI-007)
                if (r.get("mode") == "git" and r.get("newer") and not r.get("dirty")
                        and _au.auto_setting(repo)["on"]):
                    if not _au.idle(App.last_request_at) or repo.get_setting("db.compact_requested"):
                        log.info("automatic update waits: the app is in use")
                    else:
                        try:
                            git_update_now(repo, _db, r.get("target"), auto=True)
                        except RuntimeError as e:
                            log.warning("automatic update: %s", e)
            finally:
                repo.close()

        def channel(_db=db_path):
            repo = SQLiteRepository(_db)
            try:
                return _au.channel_setting(repo)
            finally:
                repo.close()
        App.update_checker = _au.UpdateChecker(save, channel_fn=channel)
        App.update_checker.start()
    if worker_enabled("GOLDINTEL_WARM"):
        from . import warmproc
        if warmproc.enabled():
            app.warm_process = warmproc.WarmProcess(db_path)
        app.warmer = CacheWarmer(app)
        app.warmer.start()
    if os.environ.get("GOLDINTEL_ALERTS", "1") != "0":
        from ..alerts import DealWatcher
        DealWatcher(db_path).start()
    from ..guides.service import GuideFeedWorker, enabled as guides_enabled
    if guides_enabled():
        App.guide_worker = GuideFeedWorker(db_path)
        App.guide_worker.start()
    from ..sources.everloot_sync import EverlootWorker, enabled as everloot_enabled
    if everloot_enabled():
        App.everloot_worker = EverlootWorker(db_path)
        App.everloot_worker.start()
    if os.environ.get("GOLDINTEL_QUESTDB", "1") != "0":
        from ..sources.questdb import QuestDataWorker
        App.quest_worker = QuestDataWorker(db_path)
        App.quest_worker.start()
    if os.environ.get("GOLDINTEL_HUB_WORKER", "1") != "0":
        from ..sources.hub import HubWorker
        App.hub_worker = HubWorker(db_path)
        App.hub_worker.start()
    if watch:
        from ..companion.autowatch import AutoWatcher
        w = AutoWatcher(db_path, os.environ.get("GOLDINTEL_SV") or None, os.environ.get("GOLDINTEL_WOW_DIR") or None)
        w.start()
        App.autowatcher = w
        log.info("watching %s", w.path() or "(no WoW folder found yet)")
    if os.environ.get("GOLDINTEL_ADDON_DATA", "1") != "0":
        from ..companion.autowatch import find_saved_variables
        from ..companion.datafile import DataFileWorker
        sv = lambda: os.environ.get("GOLDINTEL_SV") or find_saved_variables(os.environ.get("GOLDINTEL_WOW_DIR") or None)  # noqa: E731
        App.datafile_worker = DataFileWorker(db_path, sv)
        App.datafile_worker.start()
        if App.autowatcher is not None:
            # GB-147: after an import the game gets the ack, receipt and request answers at once (a quick
            # write of the user state); the prices follow with the next full build (triggered here)
            dw = App.datafile_worker
            App.autowatcher.on_import = lambda _rep: (dw.write_soon(), dw.trigger())
    return srv


class CacheWarmer:
    """Keeps the heavy pages ready: whenever the data changes (new snapshot, scan, rollup) or a
    cached page is about to expire, recompute the pages the dashboard asked for recently, so
    opening them is instant. Starts with Overview and Flipping for the default market.

    It stays out of your way (GI-052): pokes are debounced (a burst of saves or imports -> one run,
    DEBOUNCE_S after the last one, at most MAX_DELAY_S later), it starts a page only once the
    dashboard has been quiet for QUIET_S, and while a request is running its database queries pause
    (a progress handler on its own connection sleeps, which hands the CPU and the GIL to the request).
    The pages themselves are built in a separate low-priority process when possible (api/warmproc.py):
    a build on a thread here slowed every request through the interpreter lock."""

    DEBOUNCE_S = 3.0
    MAX_DELAY_S = 30.0
    QUIET_S = 0.2
    MAX_YIELD_S = 60.0                  # a page waits at most this long for a busy dashboard
    MAX_PAGES = 6                       # the most recent pages only (GB-049: up to 12 were rebuilt per batch)
    RECENT_S = 30 * 60                  # ... that the dashboard asked for in the last half hour
    # New price data must have SETTLED before pages are rebuilt for it (GB-049: every batch of a catch-up
    # started a rebuild of every recent page, ~half a core after a restart): no new batch or rollup for
    # SETTLE_S, or MAX_SETTLE_S after the first unsettled change at the latest. A save of yours changes no
    # data, so it is rebuilt as soon as the dashboard is quiet.
    SETTLE_S = 60.0
    MAX_SETTLE_S = 600.0

    def __init__(self, app: "App", every_s: float = 10.0) -> None:
        self.app, self.every_s = app, every_s
        self._wake = threading.Event()
        self._poked_at = 0.0
        self._first_poke = 0.0
        self.yielded_s = 0.0            # time spent waiting for the dashboard (shown in /api/perf)

    def _data_key(self, s):
        r = s.repo.one("SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b, "
                       "(SELECT value FROM user_setting WHERE key='rollup_version') v")
        return (r["b"], r["v"]) if r else None

    def settled(self, s, now: float | None = None) -> bool:
        """Whether the price data has been still for SETTLE_S (or has been changing for MAX_SETTLE_S)."""
        now = time.monotonic() if now is None else now
        key = self._data_key(s)
        last = getattr(self, "_data_seen", None)
        if last is None:                                 # first look (a fresh start): build at once
            self._data_seen, self._data_changed, self._unsettled_since = key, now - self.SETTLE_S, None
            return True
        if key != last:
            self._data_seen, self._data_changed = key, now
            if self._unsettled_since is None:
                self._unsettled_since = now
        if now - self._data_changed >= self.SETTLE_S or (
                self._unsettled_since is not None and now - self._unsettled_since >= self.MAX_SETTLE_S):
            self._unsettled_since = None
            return True
        return False

    def poke(self) -> None:
        now = time.monotonic()
        if not self._wake.is_set():
            self._first_poke = now
        self._poked_at = now
        self._wake.set()

    def _debounce(self) -> None:
        """After a poke: wait until DEBOUNCE_S have passed without another one (MAX_DELAY_S at most)."""
        while True:
            now = time.monotonic()
            quiet = now - self._poked_at
            if quiet >= self.DEBOUNCE_S or now - self._first_poke >= self.MAX_DELAY_S:
                return
            time.sleep(min(self.DEBOUNCE_S - quiet, 0.5) + 0.01)

    def _wait_quiet(self) -> None:
        t0 = time.monotonic()
        while App.quiet_for() < self.QUIET_S and time.monotonic() - t0 < self.MAX_YIELD_S:
            time.sleep(0.05)
        self.yielded_s += time.monotonic() - t0

    def _yield_handler(self):
        """sqlite progress handler for the warmer's connection: while a dashboard request runs, sleep in
        short steps (the request gets the CPU and the GIL), for at most MAX_YIELD_S per page."""
        state = {"t0": time.monotonic()}

        def handler() -> int:
            if App.busy() and time.monotonic() - state["t0"] < self.MAX_YIELD_S:
                t = time.monotonic()
                while App.busy() and time.monotonic() - t < 1.0:
                    time.sleep(0.005)
                self.yielded_s += time.monotonic() - t
            return 0
        return state, handler

    def seed(self, s) -> None:
        m = s.default_market()
        if m and not self.app._recent:
            with self.app._lock:
                for path, q in (("/api/overview", {"market": m}), ("/api/flips", {"market": m, "strategy": "balanced"}),
                                ("/api/briefing", {"market": m}), ("/api/cross-ah", {"market": m, "min_roi": "0.15"})):
                    self.app._recent[(path, tuple(sorted(q.items())))] = (path, q)

    def run_once(self) -> int:
        s = self.app.services()
        self.seed(s)
        fp = self.app._fingerprint(s)
        n = 0
        with self.app._lock:
            t_now = time.monotonic()                     # pages asked for recently (seeded ones count as now)
            todo = [(k, v) for k, v in self.app._recent.items()
                    if t_now - self.app._recent_at.get(k, t_now) <= self.RECENT_S]
        wp = self.app.warm_process
        state, handler = self._yield_handler()
        conn = getattr(s.repo, "conn", None)
        if conn is not None and wp is None:
            conn.set_progress_handler(handler, 20_000)
        try:
            for key, (path, q) in list(reversed(todo))[:self.MAX_PAGES]:          # the most recent
                if self.app.is_warm(key, fp):
                    continue
                try:
                    if wp is not None:       # in the child process: nothing here competes with requests
                        self.app._cached(s, path, dict(q), lambda p=path, qq=dict(q): wp.build(p, qq), True)
                    else:
                        self._wait_quiet()
                        state["t0"] = time.monotonic()
                        self.app.dispatch("GET", path, q, b"", warming=True)
                    n += 1
                except Exception as e:  # noqa: BLE001 - a page that errors is just not pre-built
                    # shown, not hidden at DEBUG (GI-099): the log and the warmer's status (/api/status workers)
                    self.failures = getattr(self, "failures", 0) + 1
                    log.warning("warm %s failed: %s", path, e)
                    w = supervisor.get("warmer")
                    if w is not None:
                        w.soft_error(f"pre-building {path} failed ({self.failures} so far): {e}")
        finally:
            if conn is not None and wp is None:
                conn.set_progress_handler(None, 0)
        return n

    def start(self) -> threading.Thread:
        def once() -> None:
            t = time.monotonic()
            y0 = self.yielded_s
            if not self.settled(self.app.services()):
                return                                   # new data is still arriving: wait (GB-049)
            n = self.run_once()
            if n:
                log.info("pre-built %s page(s) in %.1fs (%.1fs of it waiting for the dashboard)", n,
                         time.monotonic() - t, self.yielded_s - y0)

        def loop(w) -> None:
            self.app.local.keep_conn = True          # one long-lived connection for this thread
            time.sleep(3)
            while True:
                w.run(once)
                woke = self._wake.wait(w.wait_s(self.every_s))
                if woke:
                    self._debounce()
                self._wake.clear()
                if self.app.warm_process is not None:
                    self.app.warm_process.close_if_idle()      # its memory back after 10 idle minutes

        return supervisor.spawn("warmer", loop)


# Every background worker has a switch (GI-052): set it to 0 in settings.env to turn the worker off.
WORKER_SWITCHES = {
    "GOLDINTEL_WARM": "cache warmer (pre-builds the pages you opened recently)",
    "GOLDINTEL_ALERTS": "deal and undercut alerts",
    "GOLDINTEL_GUIDES_FEED": "guide feed",
    "GOLDINTEL_EVERLOOT": "Everloot drop/vendor sync",
    "GOLDINTEL_QUESTDB": "QuestieDB quest data",
    "GOLDINTEL_HUB_WORKER": "shared data repo",
    "GOLDINTEL_ADDON_DATA": "in-game data file",
    "GOLDINTEL_AHFYI_BACKFILL": "auctionhouse.fyi history backfill",
    "GOLDINTEL_GIT_UPDATES": "app updates (Mac git checkout)",
    "GOLDINTEL_MAINTENANCE": "hourly maintenance (pruning, statistics, daily backup, Compact)",
    "GOLDINTEL_BACKFILLS": "one-off demand / supply-flow / hour-of-day backfills at start",
    "GOLDINTEL_POSTCOMMIT": "post-commit jobs (rollups and calibration after imports; off = inline)",
    "GOLDINTEL_INDEX_BUILD": "one-off (batch_id, auction_ref) index on old databases at start",
    "GOLDINTEL_REKEY_VARIANTS": "one-off move of listings to the canonical variant keys after an update (backup first)",
    "GOLDINTEL_LOCK_WATCHDOG": "log of write transactions held open for long",
    "GOLDINTEL_SYNC": "scheduled Blizzard sync (needs Blizzard keys)",
    "GOLDINTEL_UPDATE_CHECK": "update checks",
}


def worker_enabled(name: str) -> bool:
    return os.environ.get(name, "1") != "0"


def _batch_ref_index(db_path: str) -> None:
    """One-off at start (GI-019): an old-layout database without the (batch_id, auction_ref) index gets
    it now, in the background, so calibration and history matching probe instead of scanning."""
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - tried again at the next start
        log.warning("observation index: %s", e)
        return
    try:
        if repo.has_batch_ref_index():
            return
        from ..writer import background
        log.info("observation index: adding (batch_id, auction_ref) to the raw listings (old layout; one-off)")
        with background("observation index"):
            res = repo.ensure_batch_ref_index()
        log.info("observation index: %s", res)
    except Exception as e:  # noqa: BLE001
        log.warning("observation index not built: %s", e)
    finally:
        repo.close()


def _rekey_variants(db_path: str) -> None:
    """One-off after updating (GI-033): listings stored under the old per-auction variant keys move to the
    canonical keys, after a backup, in background write slices (ingest/variants.auto_rekey). Not done
    (no backup possible) -> tried again at the next start."""
    from ..ingest.variants import auto_rekey
    from ..writer import background
    time.sleep(20)                       # after the start-up work (index, backfills) has had its turn
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - tried again at the next start
        log.warning("variant re-key skipped: %s", e)
        return
    try:
        res = auto_rekey(db_path, repo, turn=lambda what: background(what, conn=repo.conn))
        if res["state"] in ("done", "waiting"):
            log.info("variant re-key: %s", res)
    except Exception as e:  # noqa: BLE001 - leaves the stamp unset: tried again at the next start
        log.warning("variant re-key failed: %s", e)
    finally:
        repo.close()


def _demand_backfill(db_path: str) -> None:
    """One-off after updating: pair Blizzard snapshots imported before demand was pre-computed."""
    from ..market.demand import backfill
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - one-off; tried again at the next start
        log.warning("demand backfill skipped: %s", e)
        return
    try:
        t = time.monotonic()
        n = backfill(repo)
        if n:
            log.info("demand: paired %s older snapshots in %.1fs", n, time.monotonic() - t)
            App._cache_epoch += 1
        from ..market.flow import backfill as flow_backfill
        t = time.monotonic()
        if flow_backfill(repo):
            log.info("supply flow: paired older snapshots in %.1fs", time.monotonic() - t)
            App._cache_epoch += 1
    except Exception as e:  # noqa: BLE001
        log.warning("demand backfill failed: %s", e)
    finally:
        repo.close()
    _hours_backfill(db_path)


def _hours_backfill(db_path: str) -> None:
    """One-off after updating: fold the raw Blizzard snapshots still kept into price_hourly (market/hours.py)."""
    from ..market.hours import backfill
    try:
        repo = SQLiteRepository(db_path)
    except Exception as e:  # noqa: BLE001 - one-off; tried again at the next start
        log.warning("hour-of-day backfill skipped: %s", e)
        return
    try:
        t = time.monotonic()
        r = backfill(repo)
        if r["snapshots"] or r["pairs"]:
            log.info("hour-of-day: %s snapshots, %s pairs in %.1fs", r["snapshots"], r["pairs"], time.monotonic() - t)
            App._cache_epoch += 1
    except Exception as e:  # noqa: BLE001
        log.warning("hour-of-day backfill failed: %s", e)
    finally:
        repo.close()


def sync_once(db_path: str, client=None, now=now_ms) -> dict:
    """One scheduled cycle: Blizzard auctions -> rollups -> alerts. Errors are logged, never raised."""
    from ..flipping.engine import check_alerts
    from ..sources.blizzard import BlizzardClient, sync_auctions
    repo = None
    try:
        repo = SQLiteRepository(db_path)        # inside the try: a busy database must not escape (GI-012)
        from ..sources.hub import hub_is_fresh
        if hub_is_fresh(repo, now()) and (client is None or own_sync_enabled(repo)):
            # the shared repo is delivering: fetch only your own houses, and only those it left behind
            out = own_sync_once(repo, client, now)
            repo.set_setting("last_scheduled_sync", {**out, "at": out.get("at") or now()} if isinstance(out, dict) else out)
            return out
        svc = Services(repo, now)
        client = client or BlizzardClient(os.environ.get("GOLDINTEL_REGION", "us"))
        res = sync_auctions(repo, client, repo.get_setting("ruleset", "pvp"))
        from ..sources.house_match import match_houses
        match_houses(repo, now())
        rolled = svc.refresh_rollups(batch_ids=[r.batch_id for *_, r in res if r.batch_id])
        from ..maintenance import prune
        prune(repo, now())
        try:
            from ..market.calibration import refresh as calibrate
            calibrate(repo, now())
        except Exception as e:  # noqa: BLE001
            log.warning("demand calibration: %s", e)
        from .. import alerts
        if alerts.ARRIVAL_HOOKS:                 # deals and undercuts on the new snapshots, right away
            fired = alerts.evaluate_now(repo, "Blizzard sync")
        else:
            fired = check_alerts(repo, svc.h, now())
        out = {"batches": len(res), "accepted": sum(r.accepted for *_, r in res), "rollups": rolled,
               "alerts_fired": len(fired), "at": now()}
        repo.set_setting("last_scheduled_sync", out)
        return out
    except Exception as e:  # noqa: BLE001 - a failed cycle must not kill the server
        log.error("scheduled sync failed: %s", e)
        try:
            if repo is not None:
                repo.set_setting("last_scheduled_sync", {"error": str(e), "at": now()})
        except Exception as exc:  # noqa: BLE001
            log.warning("couldn't record the failed scheduled sync: %s", exc)
        return {"error": str(e)}
    finally:
        if repo is not None:
            repo.close()


def own_sync_enabled(repo) -> bool:
    from ..sources.own_sync import enabled
    return enabled(repo)


def own_sync_once(repo, client, now) -> dict:
    """While the data repo is current overall: download your own houses (sources/own_sync.py) whose
    newest snapshot is over 75 min old, then the usual rollups / prune / alerts / calibration."""
    from ..flipping.engine import check_alerts
    from ..sources import own_sync
    t = now()
    skipped = {"skipped": "the shared data repo is delivering the same Blizzard data", "at": t}
    if not own_sync.enabled(repo):
        return skipped
    keys = client is not None or own_sync.has_keys()
    plan = own_sync.decide(repo, t, keys=keys)
    if not keys or not plan["due"]:
        out = {**skipped, "own_houses": plan}
        repo.set_setting("own_sync.last", {"at": t, "state": plan["state"], "fetched": [], "plan": plan})
        return out
    from ..sources.blizzard import BlizzardClient
    client = client or BlizzardClient(os.environ.get("GOLDINTEL_REGION", "us"))
    r = own_sync.sync_own_houses(repo, client, t)
    svc = Services(repo, now)
    rolled = svc.refresh_rollups(batch_ids=r["batch_ids"]) if r["batch_ids"] else 0
    if r["batch_ids"]:
        from ..maintenance import prune
        prune(repo, t)
        check_alerts(repo, svc.h, t)
        try:
            from ..market.calibration import refresh as calibrate
            calibrate(repo, t)
        except Exception as e:  # noqa: BLE001
            log.warning("demand calibration: %s", e)
        App._cache_epoch += 1
    state = "error" if r["errors"] and not r["batch_ids"] else "ok"
    repo.set_setting("own_sync.last", {"at": t, "state": state, "fetched": r["fetched"], "accepted": r["accepted"],
                                       "batches": len(r["batch_ids"]), "errors": r["errors"], "plan": r["plan"]})
    return {"own_houses": r["plan"], "fetched": r["fetched"], "batches": len(r["batch_ids"]),
            "accepted": r["accepted"], "rollups": rolled, "errors": r["errors"], "at": t}


_sync_thread: threading.Thread | None = None
_OWN_SYNC_NOW = threading.Lock()                # "Run own sync now": held while that run lasts (GB-120)


def _start_own_sync_now(db_path: str) -> bool:
    """Start one "run now" sync unless one is still running. True if started."""
    if not _OWN_SYNC_NOW.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            sync_once(db_path)
        finally:
            _OWN_SYNC_NOW.release()
    try:
        threading.Thread(target=run, name="goldintel-own-sync", daemon=True).start()
    except Exception:
        _OWN_SYNC_NOW.release()
        raise
    return True


def start_background_sync(db_path: str) -> threading.Thread | None:
    """Hourly Blizzard sync whenever Blizzard credentials are present (GOLDINTEL_SYNC_MINUTES,
    minimum 15, changes the interval). Starts at most once; safe to call again after keys are saved."""
    global _sync_thread
    if _sync_thread is not None:
        return _sync_thread
    if not (os.environ.get("BLIZZARD_CLIENT_ID") and os.environ.get("BLIZZARD_CLIENT_SECRET")):
        return None
    if not worker_enabled("GOLDINTEL_SYNC"):
        return None
    interval = max(15.0, float(os.environ.get("GOLDINTEL_SYNC_MINUTES") or 60)) * 60

    def loop(w):
        while True:
            # sync_once never raises: its {"error": …} counts as a failed cycle (backs off)
            ok, r = w.run(sync_once, db_path, check=lambda r: (r or {}).get("error"))
            log.info("scheduled sync: %s", r)
            time.sleep(w.wait_s(interval))

    _sync_thread = supervisor.spawn("sync", loop)
    return _sync_thread


def _buy_trust(s: Services, rows: list[dict], limit: int = 300, *, market_id: str | None = None,
               estimate: bool = False) -> None:
    """Trust fields (P3-03) on rows you'd BUY at the row's `market_id` (or `market_id`): upgrades, event
    stock. The shared buy quote's conf, age, basis, and its flags as `trust_flags` (the rows keep their own
    `flags`); `estimate` adds that flag (a scenario's sale price is a projection)."""
    from ..market.quote import TrustModel
    tms: dict = {}
    for r in rows[:limit]:
        m, k = r.get("market_id") or market_id, r.get("item_key") or r.get("item_id")
        if not m or k is None:
            continue
        tm = tms.setdefault(m, TrustModel(s.repo, s.h, m, s.clock()))
        q = tm.buy_price(str(k))
        r.update(quote=q.to_dict(), conf=q.confidence, age=q.age_s, trust_basis=q.basis,
                 trust_flags=list(q.flags) + (["estimate"] if estimate else []))


def main() -> None:
    ap = argparse.ArgumentParser(description="Forever Gold Intelligence local server")
    ap.add_argument("--db", default=os.environ.get("GOLDINTEL_DB", "goldintel.db"))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    # GB-118: the same start/stop safety steps as `cli serve` (settings.env and Keychain, the instance
    # lock, a pending restore, the start-up check and recovery page, the update guard, the SIGTERM drain)
    from .. import cli
    raise SystemExit(cli.main(["--db", a.db, "serve", "--host", a.host, "--port", str(a.port)]))


if __name__ == "__main__":
    main()
